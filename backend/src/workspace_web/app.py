from __future__ import annotations
import json, os, re, subprocess, threading, time, requests
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import demo_workspace as dw
from demo_workspace import create, get_record, list_records, sanitize, container_status
from demo_realm import REALMS, LABELS
import web_guard
import demo_sso

STATIC=Path(__file__).resolve().parent/'static'
PRODUCT='Infoblox NIOS-XaaS Demo'
REALM_CHOICES=[{'realm':k,'label':LABELS[k],'url':v} for k,v in REALMS.items()]

# --------------------------------------------------------------------------- installer job
# Browser equivalent of install-demo.sh: each stage is reported separately so the GUI can show
# exactly which prerequisite passed or failed. Same isolation model as demo_workspace.create().
INSTALL_STEPS=[
    ('docker','Docker daemon accessible','docker info'),
    ('runtime','Isolated runtime directory ready','mkdir -m 700 <users-root>/<workspace>'),
    ('image','Demo image current','docker build (only when missing or the source changed)'),
    ('container','Isolated container started','docker run --network host --user <uid:gid> --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE -e INFOBLOX_DEMO_REALM=<realm>'),
    ('health','Backend API healthy','GET /api/health inside the container'),
    ('setup','Demo workspace initialized','demo setup (creates config.yaml for the selected Infoblox realm)'),
]
# Same flow when workspaces run as ECS tasks (INFOBLOX_DEMO_RUNTIME_BACKEND=ecs, demo_ecs.py): the image comes from ECR
# through the base task definition, so there is no docker build here.
ECS_INSTALL_STEPS=[
    ('cluster','ECS cluster reachable','ecs:DescribeClusters (the controller registered as a container instance)'),
    ('runtime','Isolated runtime directory ready','mkdir -m 700 <users-root>/<workspace>'),
    ('taskdef','Workspace task definition current','ecs:RegisterTaskDefinition <base>-<workspace> (only when it changed)'),
    ('container','Isolated ECS task started','ecs:RunTask awsvpc, no public IP, --cap-drop ALL + NET_RAW/NET_BIND_SERVICE, INFOBLOX_DEMO_REALM=<realm>'),
    ('health','Backend API healthy','GET /api/health on the task IP, port 8787'),
    ('setup','Demo workspace initialized','demo setup (run by the task before the API starts; config.yaml checked)'),
]

def install_steps():
    return ECS_INSTALL_STEPS if dw.backend()=='ecs' else INSTALL_STEPS

_installs={}
# API keys given with "connect" for a workspace whose container is still being installed: held in memory only, handed to
# the container (POST /api/credentials) after `demo setup`, and dropped when the install ends either way.
_pending_keys={}
APIKEY_STEP=('apikey','API key handed to the workspace','POST /api/credentials (kept in memory, never written to disk)')
_install_lock=threading.Lock()
# Published through AWS Verified Access (demo_sso.settings()); None = localhost/SSM mode with access codes only.
AUTH=None

def may_open(name, who, code):
    """Whether this request may use a workspace. Without SSO: its access code. With SSO: the verified owner, an
    administrator, or (for a workspace nobody owns yet) its access code, which then binds it to this user. A code
    never opens a workspace another user owns."""
    if who is None: return dw.check_code(name,code)
    if who.get('admin'): return True
    owner=(dw.registered(name) or {}).get('owner_sub')
    if owner: return owner==who['sub']
    if dw.check_code(name,code):
        dw.set_owner(name,who['sub'],who.get('email','')); return True
    return False

def is_admin(who, admin_code):
    """Administrator view for this request. With Verified Access: the signed-in email is in INFOBLOX_DEMO_SSO_ADMINS
    (signed by AWS; a code is never accepted instead). Without it: the controller's administrator code, issued with
    `demo-workspace admin-code`. That is only as strong as keeping the code private, and it unlocks the administrator
    view and administrator-managed parameters only, never another SE's workspace."""
    if AUTH: return bool(who and who.get('admin'))
    return dw.check_admin_code(admin_code)

def listed(row, who, codes):
    if who is None: return dw.check_code(row['workspace'],codes.get(row['workspace']))
    if who.get('admin') or row.get('owner_sub')==who['sub']: return True
    return not row.get('owner_sub') and dw.check_code(row['workspace'],codes.get(row['workspace']))

def _install_view(job, reveal_code=False):
    if not job: return None
    v={k:x for k,x in job.items() if k not in ('thread','access_code_once')}
    if reveal_code and job.get('access_code_once'): v['access_code']=job.pop('access_code_once')   # shown once, never stored
    if v.get('record'): v['record']=dw.public(v['record'])
    return v


def _codes(headers):
    try: data=json.loads(headers.get(web_guard.CODES_HEADER) or '{}')
    except ValueError: return {}
    return {sanitize(k):str(v) for k,v in data.items() if isinstance(k,str)} if isinstance(data,dict) else {}

def _run_install(job):
    name=job['workspace']; customer=job['customer']; steps={s['key']:s for s in job['steps']}
    def log(line):
        job['log'].append(line.rstrip()); del job['log'][:-300]
    def step(key, fn):
        s=steps[key]; s['status']='running'; s['started']=time.time()
        try:
            s['detail']=fn() or 'OK'; s['status']='ok'
        except Exception as e:
            s['status']='failed'; s['detail']=str(e); job['error']=f"{s['label']}: {e}"; raise
        finally:
            s['elapsed']=round(time.time()-s['started'],1)
    def sh(cmd, check=True):
        log('$ '+' '.join(cmd))
        p=subprocess.run(cmd,text=True,capture_output=True)
        for ln in (p.stdout+p.stderr).splitlines()[-40:]: log(ln)
        if check and p.returncode!=0: raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout).strip() else f'exit {p.returncode}')
        return p
    try:
        r=dw.record(name,customer,job.get('realm'))
        if not r.get('realm'): log('# legacy workspace without a recorded realm: the portal URL comes from its existing config.yaml')
        if dw.backend()=='ecs':
            _install_ecs(job,r,step,log)
            if 'apikey' in steps: step('apikey',lambda: _hand_over(name))
            r['status']='running'; job['record']=r; return
        def docker_ok():
            p=subprocess.run(['docker','info','--format','{{.ServerVersion}}'],text=True,capture_output=True)
            if p.returncode!=0: raise RuntimeError('Docker daemon is unavailable to the portal account')
            return f'Docker {p.stdout.strip()}'
        step('docker',docker_ok)
        step('runtime',lambda: f"{dw.ensure_dirs(r)} · port {dw.claim_port(r)['port']}")
        def image():
            if dw.image_current(): return f'{dw.IMAGE} is current (source {dw.source_fingerprint()})'
            dockerfile=dw.SOURCE_ROOT/'Dockerfile'
            if not dockerfile.exists(): raise RuntimeError(f'{dw.IMAGE} missing and no Dockerfile at {dockerfile}')
            why='missing' if not dw.image_exists() else 'out of date with the source'
            cmd=dw.build_command(); log(f'# image {why}; rebuilding'); log('$ '+' '.join(cmd))
            p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            for ln in p.stdout: log(ln)
            if p.wait()!=0: raise RuntimeError('docker build failed; see installer log')
            return f'Built {dw.IMAGE} ({why})'
        step('image',image)
        def container():
            exists=subprocess.run(['docker','inspect',r['container']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
            if exists:
                old=get_record(name)
                drift=dw.container_drift(r)
                if drift:
                    if dw.job_running(old):
                        sh(['docker','start',r['container']],check=False); r['customer']=old.get('customer') or customer
                        return f"Update pending ({'; '.join(drift)}): an operation is running, so the container was not recreated"
                    r['customer']=customer or old.get('customer','')
                    sh(['docker','rm','-f',r['container']]); sh(dw.docker_args(r)); return f"Recreated {r['container']}: {'; '.join(drift)}"
                if customer and old.get('customer')!=customer:
                    if dw.job_running(old):
                        sh(['docker','start',r['container']],check=False); r['customer']=old.get('customer') or customer
                        return "Customer label change pending: an operation is running, so the container was not recreated"
                    sh(['docker','rm','-f',r['container']]); sh(dw.docker_args(r)); return f"Recreated {r['container']} for new customer label"
                sh(['docker','start',r['container']],check=False); r['customer']=old.get('customer') or customer
                return f"Reusing existing {r['container']}"
            sh(dw.docker_args(r)); return f"Started {r['container']} on 127.0.0.1:{r['port']}"
        step('container',container)
        dw.save_registry(r)
        step('health',lambda: f"Healthy · identity {dw.wait_health(r).get('se_identity','?')}")
        where=f"{LABELS[r['realm']]} portal {REALMS[r['realm']]}" if r.get('realm') else 'portal from existing config.yaml'
        step('setup',lambda: (sh(['docker','exec',r['container'],'demo','setup']) and f'Workspace and config.yaml ready · {where}'))
        if 'apikey' in steps: step('apikey',lambda: _hand_over(name))
        r['status']='running'; job['record']=r
    except Exception as e:
        job.setdefault('error',str(e))
    finally:
        _pending_keys.pop(name,None)   # never outlives the install
        job['done']=True; job['finished']=time.time()

def _hand_over(name):
    key=_pending_keys.pop(name,None)
    if not key: raise RuntimeError('The API key is no longer held; enter it again in step 2')
    code,data=_proxy(name,'POST','/api/credentials',{'infoblox_api_key':key}); del key
    if code>=400: raise RuntimeError(data.get('error') or f'HTTP {code}')
    dw.set_account(name,data.get('account'))
    return 'Accepted' + (f" · account {data['account'].get('name') or data['account'].get('id')}" if data.get('account') else '') + (f" · {data['warning']}" if data.get('warning') else '')


def _install_ecs(job, r, step, log):
    """ECS install: cluster, directory, task definition, task (reused, or replaced when its definition drifted and no
    job runs), health on the task IP, then config.yaml written by the task's own `demo setup`."""
    name=r['workspace']; rt=dw.ecs(); customer=r.get('customer','')
    step('cluster',rt.check_cluster)
    step('runtime',lambda: f"{dw.ensure_dirs(r)} · port {dw.claim_port(r)['port']}")
    old=get_record(name)
    if dw.container_status(r)!='not-created': r['customer']=customer or old.get('customer','')
    def taskdef():
        arn,changed=rt.ensure_definition(r,dw.SHARED,dw.task_env(r))
        return ('Registered ' if changed else 'Current: ')+arn.rsplit('/',1)[-1]
    step('taskdef',taskdef)
    def task():
        if dw.container_status(r)!='not-created':
            drift=dw.runtime_drift(r)
            if not drift: return f"Reusing the running task at {rt.address(r)}"
            if dw.job_running(old):
                r['customer']=old.get('customer') or customer
                return f"Update pending ({'; '.join(drift)}): an operation is running, so the task was not replaced"
            dw.remove(r); log(f"# replacing the task: {'; '.join(drift)}")
        arn=dw.launch(r); log(f'# started {arn}')
        return f"Task running at {rt.wait_running(r)}:{dw.demo_ecs.PORT}"
    step('container',task)
    dw.save_registry(r)
    step('health',lambda: f"Healthy · identity {dw.wait_health(r).get('se_identity','?')}")
    where=f"{LABELS[r['realm']]} portal {REALMS[r['realm']]}" if r.get('realm') else 'portal from existing config.yaml'
    def setup():
        code,state=_proxy(name,'GET','/api/state')
        if code>=400 or not state.get('config_exists'): raise RuntimeError('config.yaml was not created by the task; see the task log (/infoblox-demo/workspaces)')
        return f'Workspace and config.yaml ready · {where}'
    step('setup',setup)


class AccessDenied(Exception):
    pass


def start_install(name, customer, realm=None, code=None, who=None, api_key=None):
    """Start (or rejoin) an install. A new workspace gets an access code, returned once as job['access_code_once'].
    An existing workspace needs its access code; one created before access codes needs an administrator-issued code."""
    name=sanitize(name); customer=customer.strip()
    existing=dw.registered(name)
    if existing and not may_open(name,who,code):
        if who and existing.get('owner_sub'):
            raise AccessDenied(f'Workspace {name} belongs to another user. Choose another name.')
        if not dw.has_code(name):
            raise AccessDenied(f'Workspace {name} was created before access codes. Ask the controller administrator to run: demo-workspace issue-code {name}')
        raise AccessDenied(f'Workspace {name} already exists. Enter its access code to open or update it, or choose another name.')
    # Optional label: the workspace is labelled with the Infoblox account once the API key is validated.
    if len(customer)>80: raise ValueError('Label is too long (80 characters at most)')
    realm=dw.resolve_realm(name,realm or None,dw.registered(name))   # validated before anything is started
    with _install_lock:
        cur=_installs.get(name)
        if cur and not cur.get('done'): return cur
        job={'workspace':name,'customer':customer,'realm':realm,'started':time.time(),'done':False,'error':None,'record':None,'log':[],
             'steps':[{'key':k,'label':l,'command':c,'status':'pending','detail':'','elapsed':None} for k,l,c in install_steps()+([APIKEY_STEP] if api_key else [])]}
        _installs[name]=job
        if api_key: _pending_keys[name]=api_key
        if not existing:
            r=dw.record(name,customer,realm); dw.ensure_dirs(r); dw.claim_port(r)   # claim the name before anything slow
            job['access_code_once']=dw.issue_code(name)
            if who: dw.set_owner(name,who['sub'],who.get('email',''))
        t=threading.Thread(target=_run_install,args=(job,),daemon=True); job['thread']=t; t.start()
        return job

class Unauthorized(Exception):
    pass


def workspace_name_for(acct):
    """Default workspace name for an Infoblox account: its name, then the last characters of its ID
    (e.g. "acme-bank-4f2a9c"), so one workspace per POC account."""
    base=re.sub(r'[^a-z0-9]+','-',(acct.get('name') or '').lower()).strip('-')[:32].strip('-')
    ident=re.sub(r'[^a-z0-9]','',str(acct.get('id') or '').lower())[-6:]
    return sanitize('-'.join(x for x in (base or 'account',ident) if x))


def connect(api_key, realm, name=None, code=None, who=None, fetch=None, codes=None):
    """Step 1 of the Demo Center: the SE gives only the API key and the realm. The key's Infoblox account names and
    labels the workspace. A workspace already running gets the key and is reopened; otherwise it is installed (or
    restarted) and the key is handed over after setup. Returns (http_status, body)."""
    import demo_account
    from demo_apikey import ApiKeyError, clean_api_key
    try: key=clean_api_key(str(api_key or ''))
    except ApiKeyError as e: raise ValueError(str(e))
    if not key: raise ValueError('Infoblox API key is required')
    if not realm: raise ValueError('Select the Infoblox realm (US, EU, Sydney or Stage) your tenant lives in')
    realm=dw.check_realm(realm)
    acct=None
    try: acct=(fetch or demo_account.fetch)(REALMS[realm],key)
    except demo_account.AccountError as e:
        if e.kind=='unauthorized': raise Unauthorized(f'{e}. Check that the key belongs to the {LABELS[realm]} portal.')
        if not name: raise ValueError(f'{e}. Enter a workspace name under "Workspace name (optional)" to continue without the account label.')
    name=sanitize(name) if name else workspace_name_for(acct)
    code=code or (codes or {}).get(name)   # the browser sends every code it holds: it cannot know the derived name
    existing=dw.registered(name)
    if existing and not may_open(name,who,code):
        if who and existing.get('owner_sub'):
            raise AccessDenied(f'Workspace {name} for this account belongs to another user. Enter a different workspace name.')
        raise AccessDenied(f'Workspace {name} for this account already exists. Open it with its access code (below), '
                           'or enter a different workspace name.')
    if existing and existing.get('realm') and existing['realm']!=realm:
        raise ValueError(f"Workspace {name} is set up for the {LABELS.get(existing['realm'],existing['realm'])} portal, not {LABELS[realm]}.")
    if existing and container_status(existing)=='running' and not (_installs.get(name) and not _installs[name].get('done')):
        st,data=_proxy(name,'POST','/api/credentials',{'infoblox_api_key':key})
        if st>=400: return st,data
        dw.set_account(name,data.get('account') or acct)
        return 200,{'workspace':name,'opened':True,'account':data.get('account') or acct,'warning':data.get('warning')}
    label='' if existing else demo_account.label(acct)
    job=start_install(name,label,realm,code,who,api_key=key)
    if acct: dw.set_account(name,acct)
    return 202,{**(_install_view(job,reveal_code=True) or {}),'account':acct}

# --------------------------------------------------------------------------- per-workspace proxy
PROXY_GET={'/state','/config','/health','/insights'}
PROXY_POST={'/readiness','/credentials','/config','/job/stop','/schedule','/schedule/stop','/expiry/extend'}
RUN_RE=re.compile(r'^/run/[a-z]+$')

def _target(name):
    r=get_record(name); return r, dw.base_url(r)

def _proxy(name, method, path, body=None, timeout=30, admin=False):
    r=get_record(name)
    if container_status(r)!='running': raise RuntimeError(f"Workspace {name} is not running")
    base=dw.base_url(r)
    # Headers are built here, never copied from the browser: only the portal can mark a request as administrator.
    headers={**dw.runtime_headers(r),**({web_guard.ADMIN_HEADER:'1'} if admin else {})}
    q=requests.request(method,base+path,json=body,headers=headers,timeout=timeout)
    try: payload=q.json()
    except Exception: payload={'error':q.text[:1000]}
    return q.status_code,payload

def _split(p):
    parts=p.split('/')
    return sanitize(parts[3]), '/'+'/'.join(parts[4:])

class H(BaseHTTPRequestHandler):
    def _json(self,obj,status=200):
        b=json.dumps(obj,default=str).encode(); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def _body(self):
        n=int(self.headers.get('Content-Length','0') or 0); return json.loads(self.rfile.read(n) or b'{}')
    def _refused(self,method):
        why=web_guard.rejection(self.headers,method)
        if why: self._json({'error':why},403); return True
        self.who=None; self.admin=False
        if AUTH:
            # Every request, static files included, needs a Verified Access identity signed by our instance.
            try: self.who=demo_sso.verify(self.headers.get(demo_sso.HEADER),AUTH)
            except demo_sso.Denied as e: self._json({'error':str(e),'sign_in':True},401); return True
        self.admin=is_admin(self.who,self.headers.get(web_guard.ADMIN_CODE_HEADER))
        return False
    def do_GET(self):
        p=urlparse(self.path).path
        if self._refused('GET'): return
        if p=='/api/health': return self._json({'ok':True,'product':PRODUCT,'mode':'workspace-manager','bind':'verified-access' if AUTH else 'localhost','auth':'verified-access' if AUTH else 'access-code','user':(self.who or {}).get('email'),
                                                 'admin':self.admin,'admin_login':'sso' if AUTH else ('code' if dw.has_admin_code() else None),'realms':REALM_CHOICES,'install_steps':[{'key':k,'label':l,'command':c} for k,l,c in install_steps()],'runtime_backend':dw.backend()})
        if p=='/api/workspaces':
            # Only the signed-in user's workspaces (SSO), or those whose access codes this browser holds: SEs do not see each other's demos.
            codes=_codes(self.headers)
            rows=[r for r in list_records() if listed(r,self.who,codes)]
            return self._json({'workspaces':rows})
        if p.startswith('/api/workspaces/') and p.count('/')>=4:
            try: name,tail=_split(p)
            except ValueError as e: return self._json({'error':str(e)},400)
            if not may_open(name,self.who,self.headers.get(web_guard.CODE_HEADER)):
                return self._json({'error':f'Access code required for workspace {name}' if self.who is None else f'Workspace {name} belongs to another user, or needs its access code'},401 if self.who is None else 403)
            if tail=='/install': return self._json(_install_view(_installs.get(name)) or {'error':'No installer run for this workspace in this portal session'},200 if name in _installs else 404)
            if tail not in PROXY_GET: return self._json({'error':'Unsupported workspace resource'},404)
            try: code,data=_proxy(name,'GET','/api'+tail,admin=self.admin); return self._json(data,code)
            except Exception as e: return self._json({'error':str(e)},503)
        if p=='/': p='/index.html'
        f=(STATIC/p.lstrip('/')).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file(): self.send_error(404); return
        ct={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'application/javascript; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.json':'application/json'}.get(f.suffix,'application/octet-stream')
        b=f.read_bytes(); self.send_response(200); self.send_header('Content-Type',ct); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        p=urlparse(self.path).path
        if self._refused('POST'): return
        try: body=self._body()
        except Exception as e: return self._json({'error':f'Invalid JSON: {e}'},400)
        if p=='/api/workspaces/connect':
            try:
                st,out=connect(body.get('infoblox_api_key'),body.get('realm'),body.get('workspace') or None,
                               self.headers.get(web_guard.CODE_HEADER),self.who,codes=_codes(self.headers))
                return self._json(out,st)
            except Unauthorized as e: return self._json({'error':str(e)},401)
            except AccessDenied as e: return self._json({'error':str(e)},403)
            except ValueError as e: return self._json({'error':str(e)},400)
            except Exception as e: return self._json({'error':f'Could not connect: {type(e).__name__}: {e}'},503)
        if p=='/api/workspaces/install':
            try: return self._json(_install_view(start_install(body.get('workspace',''),str(body.get('customer','')),body.get('realm'),
                                                               self.headers.get(web_guard.CODE_HEADER),self.who),reveal_code=True),202)
            except AccessDenied as e: return self._json({'error':str(e)},403)
            except ValueError as e: return self._json({'error':str(e)},400)
        if p=='/api/workspaces/open':
            # Legacy one-shot flow kept for scripted callers.
            try:
                name=sanitize(body.get('workspace','')); customer=str(body.get('customer','')).strip(); key=str(body.get('infoblox_api_key','')).strip()
                if not key: return self._json({'error':'Infoblox API key is required'},400)
                if dw.registered(name) and not may_open(name,self.who,self.headers.get(web_guard.CODE_HEADER)):
                    return self._json({'error':f'Access code required for workspace {name}'},403)
                new=not dw.registered(name)
                try: r=create(name,customer,realm=body.get('realm'))
                except ValueError as e: return self._json({'error':str(e)},400)
                code,data=_proxy(name,'POST','/api/credentials',{'infoblox_api_key':key})
                if code>=400: return self._json(data,code)
                dw.set_account(name,data.get('account'))
                code,ready=_proxy(name,'POST','/api/readiness',{},timeout=120)
                if code>=400: return self._json(ready,code)
                _,state=_proxy(name,'GET','/api/state')
                out={'workspace':dw.public(r),'readiness':ready,'state':state}
                if new:
                    out['access_code']=dw.issue_code(name)
                    if self.who: dw.set_owner(name,self.who['sub'],self.who.get('email',''))
                return self._json(out)
            except Exception as e: return self._json({'error':str(e)},500)
        if p.startswith('/api/workspaces/') and p.count('/')>=4:
            try: name,tail=_split(p)
            except ValueError as e: return self._json({'error':str(e)},400)
            if not may_open(name,self.who,self.headers.get(web_guard.CODE_HEADER)):
                return self._json({'error':f'Access code required for workspace {name}' if self.who is None else f'Workspace {name} belongs to another user, or needs its access code'},401 if self.who is None else 403)
            if tail not in PROXY_POST and not RUN_RE.match(tail): return self._json({'error':'Unsupported workspace action'},404)
            try:
                long_call=tail in ('/readiness','/run/deploy')
                code,data=_proxy(name,'POST','/api'+tail,body,timeout=120 if long_call else 30,admin=self.admin)
                if tail=='/credentials' and code<400 and isinstance(data,dict): dw.set_account(name,data.get('account'))
                return self._json(data,code)
            except Exception as e: return self._json({'error':str(e)},503)
        return self._json({'error':'Not found'},404)
    def log_message(self,*_): pass

def serve(host='127.0.0.1',port=8787):
    global AUTH
    AUTH=demo_sso.settings()     # raises on a half-configured Verified Access setup
    if host not in ('127.0.0.1','localhost','::1') and not AUTH and os.environ.get('INFOBLOX_DEMO_ALLOW_REMOTE_WEB')!='1':
        raise RuntimeError('Workspace Manager is localhost-only unless published through Verified Access (INFOBLOX_DEMO_AUTH=verified-access)')
    print(f'{PRODUCT} Workspace Manager')
    if AUTH: print(f"Sign-in: AWS Verified Access ({AUTH['signer']}); every request must carry a signed identity")
    print(f'Web UI: http://{host}:{port}')
    print('SE workflow is browser-only; Docker/CLI commands are admin/debug operations.')
    ThreadingHTTPServer((host,port),H).serve_forever()
