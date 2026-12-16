from __future__ import annotations
import contextlib, hashlib, hmac, json, os, re, secrets, socket, subprocess, time
from pathlib import Path
import requests
from demo_realm import REALMS, LABELS, ENV as REALM_ENV
import web_guard
import demo_ecs
try:
    import fcntl
except ImportError:  # pragma: no cover - the portal runs on Linux
    fcntl = None

BASE = Path(os.environ.get('INFOBLOX_DEMO_USERS_ROOT','/var/lib/infoblox-nios-xaas-demo/users'))
REGISTRY = Path(os.environ.get('INFOBLOX_DEMO_REGISTRY','/var/lib/infoblox-nios-xaas-demo/workspaces.json'))
# Same image and tag as install-demo.sh (tests keep the two in step).
IMAGE = os.environ.get('INFOBLOX_DEMO_IMAGE','infoblox-nios-xaas-demo-backend-mvp:1.3.0')
# Shared by every runtime on this controller (installer and Workspace Manager alike): the reservation registry.
SHARED = Path(os.environ.get('INFOBLOX_DEMO_SHARED_DIR','/var/lib/infoblox-nios-xaas-demo-shared'))
PORT_BASE = int(os.environ.get('INFOBLOX_DEMO_PORT_BASE','18000'))
PORT_SPAN = int(os.environ.get('INFOBLOX_DEMO_PORT_SPAN','1000'))
SOURCE_ROOT = Path(os.environ.get('INFOBLOX_DEMO_SOURCE_ROOT', str(Path(__file__).resolve().parents[2])))


def sanitize(name:str)->str:
    s=re.sub(r'[^a-z0-9._-]+','-',name.strip().lower()).strip('-._')
    if not s or len(s)>48: raise ValueError('SE workspace name must be 1-48 safe characters')
    return s


def port_for(name:str)->int:
    n=int.from_bytes(hashlib.sha256(name.encode()).digest()[:4],'big')
    return PORT_BASE + (n % PORT_SPAN)


def mac_prefix_for(name:str)->str:
    d=bytearray(hashlib.sha256(name.encode()).digest()[:2])
    return f'02:{d[0]:02x}:{d[1]:02x}'


def check_realm(realm):
    if realm is None or realm=='': return None
    if realm not in REALMS: raise ValueError(f"Unknown Infoblox realm {realm!r}; choose one of: {', '.join(f'{k} ({LABELS[k]})' for k in REALMS)}")
    return realm


def record(name:str, customer:str='', realm=None)->dict:
    """Workspace record. A registered workspace keeps its allocated port; a new one gets its hash candidate until
    claim_port() reserves a free one."""
    name=sanitize(name); p=BASE/name
    port=(_registry_data().get(name) or {}).get('port') or port_for(name)
    return {'workspace':name,'customer':customer.strip(),'container':f'infoblox-demo-{name}',
            'path':str(p),'port':port,'mac_prefix':mac_prefix_for(name),'realm':check_realm(realm)}


@contextlib.contextmanager
def _registry_lock():
    """Serialize registry read-modify-write across portal threads and processes."""
    REGISTRY.parent.mkdir(parents=True,exist_ok=True)
    with open(REGISTRY.parent/(REGISTRY.name+'.lock'),'a+') as fp:
        if fcntl: fcntl.flock(fp.fileno(),fcntl.LOCK_EX)
        try: yield
        finally:
            if fcntl: fcntl.flock(fp.fileno(),fcntl.LOCK_UN)


def _port_bound(port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
        try: s.bind(('127.0.0.1',port)); return False
        except OSError: return True


def claim_port(r):
    """Reserve a loopback port unique among registered workspaces and record the workspace (atomic under the lock).

    The port is the hash candidate or the next free one after it. A registered workspace keeps its port unless it
    collides with another workspace's and its own container does not exist yet. Returns the record."""
    with _registry_lock():
        data=_registry_data(); name=r['workspace']
        others={int(v.get('port')) for k,v in data.items() if k!=name and v.get('port')}
        have=(data.get(name) or {}).get('port')
        if have and (int(have) not in others or container_status(data[name])!='not-created'):
            r['port']=int(have)
        else:
            start=port_for(name)-PORT_BASE
            for i in range(PORT_SPAN):
                cand=PORT_BASE+(start+i)%PORT_SPAN
                if cand not in others and not _port_bound(cand): r['port']=cand; break
            else: raise RuntimeError(f'No free workspace port in {PORT_BASE}-{PORT_BASE+PORT_SPAN-1}')
        # Reserve the port only. An existing entry keeps its customer, realm and other fields: the caller decides later
        # whether the container is recreated and then records the final state with save_registry().
        # Per-container secret: only the Workspace Manager knows it, so the container's port cannot be used directly.
        r['runtime_token']=(data.get(name) or {}).get('runtime_token') or secrets.token_urlsafe(24)
        fresh={k:v for k,v in r.items() if k not in ('health','status')}
        # One MAC prefix per runtime on the whole controller, from the shared registry (installer runtimes use it too).
        try:
            import demo_allocator
            r['mac_prefix']=demo_allocator.Allocator(SHARED/'allocations.db').mac_prefix(name)
        except Exception:
            pass
        data[name]={**fresh,**(data.get(name) or {}),'port':r['port'],'mac_prefix':r['mac_prefix'],'runtime_token':r['runtime_token']}
        _write_registry(data)
    return r


def runtime_headers(r):
    """Headers for portal-to-container calls: pass the CSRF guard, name the runtime we expect to reach and prove we are
    the Workspace Manager (the container refuses API calls without its runtime token)."""
    h={web_guard.HEADER:'workspace-manager',web_guard.RUNTIME_HEADER:r['workspace']}
    tok=r.get('runtime_token') or (_registry_data().get(r['workspace']) or {}).get('runtime_token')
    if tok: h[web_guard.RUNTIME_TOKEN_HEADER]=tok
    if demo_ecs.enabled(): h['Host']=f'127.0.0.1:{demo_ecs.PORT}'   # the task API keeps its loopback Host check; the token authenticates
    return h


# --------------------------------------------------------------------------- runtime backend (docker | ecs)
_ecs=None


def ecs():
    """The ECS runtime (INFOBLOX_DEMO_RUNTIME_BACKEND=ecs), created once; settings come from the portal environment."""
    global _ecs
    if _ecs is None: _ecs=demo_ecs.EcsRuntime()
    return _ecs


def backend():
    return 'ecs' if demo_ecs.enabled() else 'docker'


def task_env(r):
    """Environment of an ECS workspace task (no secrets: the runtime token goes in a RunTask override)."""
    env={'HOME':'/workspace','PYTHONUNBUFFERED':'1','INFOBLOX_DEMO_WORKSPACE':'/workspace',
         'INFOBLOX_DEMO_REGISTRY_DB':'/registry/allocations.db','INFOBLOX_DEMO_OWNER':r['workspace'],
         'INFOBLOX_DEMO_CUSTOMER':r.get('customer',''),'INFOBLOX_DEMO_RUNTIME_ID':r['workspace'],
         'INFOBLOX_DEMO_DHCP_MAC_PREFIX':r['mac_prefix'],'INFOBLOX_DEMO_ALLOW_REMOTE_WEB':'1'}
    if r.get('realm'): env[REALM_ENV]=r['realm']
    return env


def secret_env(r):
    tok=r.get('runtime_token') or (_registry_data().get(r['workspace']) or {}).get('runtime_token')
    return {'INFOBLOX_DEMO_RUNTIME_TOKEN':tok} if tok else {}


def base_url(r):
    """Where the workspace API answers: 127.0.0.1:<port> for a host-network container, the task IP for ECS."""
    if demo_ecs.enabled(): return f"http://{ecs().address(r)}:{demo_ecs.PORT}"
    return f"http://127.0.0.1:{r['port']}"


def runtime_drift(r):
    return ecs().drift(r,SHARED,task_env(r)) if demo_ecs.enabled() else container_drift(r)


def launch(r):
    """Start a new container or ECS task for r (nothing must be running for it)."""
    if demo_ecs.enabled(): return ecs().run(r,SHARED,task_env(r),secret_env(r))
    subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)


def remove(r):
    if demo_ecs.enabled(): return ecs().stop(r,'Replaced by the Workspace Manager')
    subprocess.run(['docker','rm','-f',r['container']],check=True,stdout=subprocess.DEVNULL)


SECRET_FIELDS=('code_hash','code_salt','runtime_token')


def _code_hash(code, salt):
    return hashlib.pbkdf2_hmac('sha256', code.encode(), bytes.fromhex(salt), 200_000).hex()


def issue_code(name):
    """Issue (or rotate) the workspace's access code. Only its salted hash is stored; the code is returned once."""
    name=sanitize(name); code=secrets.token_urlsafe(18); salt=secrets.token_hex(16)
    with _registry_lock():
        data=_registry_data()
        rec=data.get(name) or record(name)
        rec.update(code_hash=_code_hash(code,salt),code_salt=salt,code_issued_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        data[name]={k:v for k,v in rec.items() if k not in ('health','status')}
        _write_registry(data)
    return code


def check_code(name, code):
    """True when ``code`` is the workspace's access code (constant-time)."""
    rec=_registry_data().get(sanitize(name)) or {}
    if not (code and rec.get('code_hash') and rec.get('code_salt')): return False
    return hmac.compare_digest(_code_hash(code,rec['code_salt']),rec['code_hash'])


def has_code(name):
    return bool((_registry_data().get(sanitize(name)) or {}).get('code_hash'))


# Administrator code (localhost/SSM mode): switches a browser session to the administrator view of the Demo Center.
# One per controller, beside the registry, mode 0600; only its salted hash is stored. With Verified Access the
# administrator list in portal.env (INFOBLOX_DEMO_SSO_ADMINS) is used instead.
def admin_code_file():
    return REGISTRY.parent/'admin-code.json'


_admin_ok = {}   # sha256(code) -> stored hash it matched; avoids a PBKDF2 run on every polled request


def issue_admin_code():
    """Issue (or rotate) the controller's administrator code; returned once."""
    code=secrets.token_urlsafe(18); salt=secrets.token_hex(16)
    f=admin_code_file(); f.parent.mkdir(parents=True,exist_ok=True)
    tmp=f.with_name(f.name+'.tmp')
    tmp.write_text(json.dumps({'code_hash':_code_hash(code,salt),'code_salt':salt,
                               'issued_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())})+'\n')
    os.chmod(tmp,0o600); os.replace(tmp,f); _admin_ok.clear()
    return code


def remove_admin_code():
    """Turn the administrator code off. Returns True when one existed."""
    _admin_ok.clear()
    try: admin_code_file().unlink(); return True
    except FileNotFoundError: return False


def _admin_record():
    try: d=json.loads(admin_code_file().read_text())
    except (OSError,ValueError): return {}
    return d if isinstance(d,dict) and d.get('code_hash') and d.get('code_salt') else {}


def has_admin_code():
    return bool(_admin_record())


def check_admin_code(code):
    """True when ``code`` is the controller's administrator code (constant-time; a rotated code stops matching)."""
    rec=_admin_record()
    if not (code and rec): return False
    key=hashlib.sha256(code.encode()).hexdigest()
    if _admin_ok.get(key)==rec['code_hash']: return True
    if hmac.compare_digest(_code_hash(code,rec['code_salt']),rec['code_hash']):
        _admin_ok.clear(); _admin_ok[key]=rec['code_hash']; return True
    return False


OWNER_FIELDS=('owner_sub','owner_email','owner_since')


def set_owner(name, sub, email=''):
    """Bind a workspace to a verified SSO user (Verified Access 'sub'). sub=None clears the owner (administrator)."""
    name=sanitize(name)
    with _registry_lock():
        data=_registry_data(); rec=data.get(name)
        if rec is None: raise ValueError(f'Workspace {name} is not registered')
        if sub: rec.update(owner_sub=str(sub),owner_email=str(email or ''),owner_since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        else:
            for k in OWNER_FIELDS: rec.pop(k,None)
        data[name]=rec; _write_registry(data)


def public(r):
    """A record without its secrets, for any output."""
    return {k:v for k,v in r.items() if k not in SECRET_FIELDS}


def resolve_realm(name, requested, existing):
    """Realm for an install/open request.

    New workspace: an explicit realm is required. Existing workspace: the recorded realm is kept and a different
    request is refused (its config.yaml and any deployment belong to that portal). A legacy workspace recorded
    before realms existed keeps no pin; its portal comes from its own config.yaml."""
    requested=check_realm(requested)
    if not existing:
        if not requested: raise ValueError('Select the Infoblox realm (US, EU, Sydney or Stage) for a new workspace')
        return requested
    have=existing.get('realm')
    if have and requested and requested!=have:
        raise ValueError(f"Workspace {name} is installed for {LABELS.get(have,have)}; it cannot be switched to {LABELS[requested]}. "
                         'Create a new workspace for a different realm.')
    return have


def ensure_dirs(r):
    p=Path(r['path']); p.mkdir(parents=True,exist_ok=True); os.chmod(p,0o700)
    SHARED.mkdir(parents=True,exist_ok=True); os.chmod(SHARED,0o700)
    return p


def image_exists()->bool:
    return subprocess.run(['docker','image','inspect',IMAGE],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0


SOURCE_LABEL='infoblox.demo.source'
SOURCE_PARTS=('backend','config','data','vendor','helpers','requirements.txt','Dockerfile','pyproject.toml','.dockerignore')


def source_fingerprint()->str:
    """Content hash of everything that goes into the image, so a git pull triggers a rebuild."""
    h=hashlib.sha256()
    for part in SOURCE_PARTS:
        p=SOURCE_ROOT/part
        if p.is_file(): files=[p]
        elif p.is_dir(): files=sorted(x for x in p.rglob('*') if x.is_file() and '__pycache__' not in x.parts and not any(y.endswith('.egg-info') for y in x.parts))
        else: continue
        for f in files:
            h.update(f.relative_to(SOURCE_ROOT).as_posix().encode()); h.update(bytes(1)); h.update(f.read_bytes())
    return h.hexdigest()[:16]


def image_fingerprint()->str:
    x=subprocess.run(['docker','image','inspect','-f','{{index .Config.Labels "%s"}}'%SOURCE_LABEL,IMAGE],text=True,capture_output=True)
    return x.stdout.strip() if x.returncode==0 else ''


def image_current()->bool:
    return image_exists() and image_fingerprint()==source_fingerprint()


def build_command()->list:
    return ['docker','build','--label',f'{SOURCE_LABEL}={source_fingerprint()}','-t',IMAGE,str(SOURCE_ROOT)]


def ensure_image():
    if image_current(): return
    dockerfile=SOURCE_ROOT/'Dockerfile'
    if not dockerfile.exists(): raise RuntimeError(f'Docker image {IMAGE} is missing and Dockerfile was not found at {dockerfile}')
    subprocess.run(build_command(),check=True)


CAPS=('NET_RAW','NET_BIND_SERVICE')   # bounding set for the capability-scoped traffic helpers


def runtime_user():
    """Numeric uid:gid of the portal account. Containers run as this identity so they can write the
    0700 workspace directory without DAC capabilities (same model as install-demo.sh)."""
    return f"{os.getuid()}:{os.getgid()}"


def docker_args(r):
    # Mirrors install-demo.sh: host networking (instance-role/IMDS access and the DHCP relay path),
    # numeric UID/GID with HOME=/workspace, all capabilities dropped except NET_RAW and NET_BIND_SERVICE,
    # never privileged. The non-root process itself gets no effective capabilities; the bounding set only
    # lets the image's file-capability helpers (dras, ibdemo-dnssend) use them.
    # The per-workspace web UI binds to 127.0.0.1:<port> on the host itself.
    return ['docker','run','-d','--name',r['container'],'--restart','unless-stopped','--network','host',
            '--user',runtime_user(),'-e','HOME=/workspace',
            '--cap-drop','ALL',*[x for c in CAPS for x in ('--cap-add',c)],
            '-v',f"{r['path']}:/workspace",'-v',f"{SHARED}:/registry",'-e','INFOBLOX_DEMO_REGISTRY_DB=/registry/allocations.db',
            '-e','PYTHONUNBUFFERED=1',
            '-e','INFOBLOX_DEMO_WORKSPACE=/workspace','-e',f"INFOBLOX_DEMO_OWNER={r['workspace']}",
            '-e',f"INFOBLOX_DEMO_CUSTOMER={r['customer']}",'-e',f"INFOBLOX_DEMO_RUNTIME_ID={r['workspace']}",
            '-e',f"INFOBLOX_DEMO_DHCP_MAC_PREFIX={r['mac_prefix']}",
            *(['-e',f"INFOBLOX_DEMO_RUNTIME_TOKEN={r['runtime_token']}"] if r.get('runtime_token') else []),
            *(['-e',f"{REALM_ENV}={r['realm']}"] if r.get('realm') else []),
            IMAGE,'demo','web','foreground','--host','127.0.0.1','--port',str(r['port'])]


def container_drift(r):
    """Reasons an existing container no longer matches docker_args() (empty list = up to date)."""
    x=subprocess.run(['docker','inspect','-f','{{.HostConfig.NetworkMode}}|{{.Config.User}}|{{.Image}}|{{join .HostConfig.CapAdd ","}}|{{range .Config.Env}}{{println .}}{{end}}',r['container']],text=True,capture_output=True)
    if x.returncode!=0: return []
    net,user,img,caps,env=(x.stdout.strip().split('|',4)+['','','','',''])[:5]
    have={c.strip().upper().removeprefix('CAP_') for c in caps.split(',') if c.strip()}
    want=subprocess.run(['docker','image','inspect','-f','{{.Id}}',IMAGE],text=True,capture_output=True).stdout.strip()
    out=[]
    if net!='host': out.append(f'network mode {net or "default"} (expected host)')
    if user!=runtime_user(): out.append(f'user {user or "root"} (expected {runtime_user()})')
    if want and img and img!=want: out.append('built from an older image')
    missing=[c for c in CAPS if c not in have]
    if missing: out.append(f"missing capability {', '.join(missing)} for the traffic helpers")
    if r.get('realm') and f"{REALM_ENV}={r['realm']}" not in env.splitlines(): out.append(f"realm not pinned to {LABELS[r['realm']]}")
    if 'INFOBLOX_DEMO_REGISTRY_DB=/registry/allocations.db' not in env.splitlines(): out.append('no shared reservation registry mounted')
    if r.get('runtime_token') and f"INFOBLOX_DEMO_RUNTIME_TOKEN={r['runtime_token']}" not in env.splitlines(): out.append('container API not protected by a runtime token')
    return out


def job_running(r):
    """True if the workspace backend reports a running job (never recreate a container mid-operation)."""
    try:
        q=requests.get(base_url(r)+"/api/state",headers=runtime_headers(r),timeout=3)
        if q.status_code==409: return True     # another runtime answers on this port: never treat it as idle
        return bool(((q.json() or {}).get('job') or {}).get('running'))
    except Exception:
        return False


def _registry_data():
    try: return json.loads(REGISTRY.read_text())
    except Exception: return {}


def _write_registry(data):
    tmp=REGISTRY.with_name(REGISTRY.name+'.tmp')
    tmp.write_text(json.dumps(data,indent=2)+'\n'); os.chmod(tmp,0o600); os.replace(tmp,REGISTRY)


def save_registry(r):
    with _registry_lock():
        data=_registry_data()
        clash=[k for k,v in data.items() if k!=r['workspace'] and v.get('port')==r.get('port')]
        if clash: raise RuntimeError(f"Port {r.get('port')} is already allocated to workspace {clash[0]}; refusing to record {r['workspace']}")
        old=data.get(r['workspace']) or {}
        keep={k:old[k] for k in SECRET_FIELDS+('code_issued_at','account')+OWNER_FIELDS if k in old and k not in r}   # never drop secrets, the owner or the account
        data[r['workspace']]={**{k:v for k,v in r.items() if k not in ('health','status')},**keep}
        _write_registry(data)


def registered(name):
    """The saved registry entry for a workspace, or None if it was never installed by this portal."""
    return _registry_data().get(sanitize(name))


def get_record(name):
    name=sanitize(name); data=_registry_data()
    return data.get(name) or record(name)


def container_status(r):
    if demo_ecs.enabled(): return ecs().status(r)
    x=subprocess.run(['docker','inspect','-f','{{.State.Status}}',r['container']],text=True,capture_output=True)
    return (x.stdout.strip() if x.returncode==0 else 'not-created') or 'unknown'


def wait_health(r, timeout=45):
    if demo_ecs.enabled(): ecs().wait_running(r)
    url=base_url(r)+"/api/health"; end=time.time()+timeout; last=''
    where=url.split('/api/')[0].removeprefix('http://')
    while time.time()<end:
        try:
            q=requests.get(url,headers=runtime_headers(r),timeout=2)
            if q.ok:
                h=q.json(); got=h.get('runtime_id')
                if got is not None and got!=r['workspace']:
                    raise RuntimeError(f"{where} is answered by runtime {got!r}, not {r['workspace']!r}; refusing to use it")
                return h
            if q.status_code==409: raise RuntimeError(f"{where} is answered by another runtime: {(q.json() or {}).get('error')}")
            last=f'HTTP {q.status_code}'
        except requests.RequestException as e: last=str(e)
        time.sleep(1)
    raise RuntimeError(f'Workspace container started but web health did not become ready: {last}')


def create(name,customer='', build_if_missing=True, realm=None):
    r=record(name,customer,resolve_realm(sanitize(name),realm,registered(name))); ensure_dirs(r); claim_port(r)
    if demo_ecs.enabled(): return _create_ecs(r,customer)
    if build_if_missing: ensure_image()
    inspect=subprocess.run(['docker','inspect',r['container']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if inspect.returncode==0:
        # Existing container keeps its original env/customer. Recreate only when customer label changed.
        old=get_record(name)
        drift=container_drift(r)
        if drift and not job_running(old):
            subprocess.run(['docker','rm','-f',r['container']],check=True,stdout=subprocess.DEVNULL)
            r['customer']=customer or old.get('customer','')
            subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)
        elif customer and old.get('customer') != customer and not job_running(old):
            subprocess.run(['docker','rm','-f',r['container']],check=True,stdout=subprocess.DEVNULL)
            subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)
        else:
            subprocess.run(['docker','start',r['container']],check=False,stdout=subprocess.DEVNULL)
            r['customer']=old.get('customer') or customer
    else:
        subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)
    save_registry(r); health=wait_health(r); r['health']=health; r['status']='running'; return r


def _create_ecs(r, customer):
    """ECS version of create(): reuse the running task, replace it when its definition drifted (never mid-job)."""
    old=get_record(r['workspace']); r['customer']=customer or old.get('customer','')
    if container_status(r)!='not-created':
        drift=runtime_drift(r)
        if drift and not job_running(old):
            remove(r); launch(r)
        elif drift:
            r['customer']=old.get('customer') or customer
    else:
        launch(r)
    save_registry(r); health=wait_health(r); r['health']=health; r['status']='running'; return r


def stop(name):
    r=get_record(name)
    if demo_ecs.enabled(): ecs().stop(r); return r
    subprocess.run(['docker','stop',r['container']],check=True,stdout=subprocess.DEVNULL); return r


def start(name):
    """Start a workspace container. One that no longer matches docker_args() (an older image, another uid:gid after a
    move to the service account, a missing setting) is recreated instead, keeping its files, customer and realm;
    the reasons are returned in r['recreated']. A running job is never interrupted: then the old container is started."""
    r=get_record(name)
    status=container_status(r)
    drift=runtime_drift(r) if status!='not-created' else []
    if drift and not job_running(r):
        r=create(name,r.get('customer',''),build_if_missing=False,realm=r.get('realm'))
        r['recreated']=drift; return r
    if demo_ecs.enabled():
        if status=='not-created': launch(r)
        wait_health(r); return r
    subprocess.run(['docker','start',r['container']],check=True,stdout=subprocess.DEVNULL); wait_health(r); return r


def set_account(name, acct):
    """Record the Infoblox account (name and ID only) a workspace's API key belongs to; it labels the workspace."""
    import demo_account
    name=sanitize(name)
    if not isinstance(acct,dict): return
    keep={'name':demo_account._clean(acct.get('name')),'id':demo_account._clean(acct.get('id'),64),
          'checked_at':demo_account._clean(acct.get('checked_at'),32)}
    if not (keep['name'] or keep['id']): return
    with _registry_lock():
        data=_registry_data(); rec=data.get(name)
        if rec is None: return
        rec['account']=keep; data[name]=rec; _write_registry(data)


INVENTORY_FIELDS=('deployment_id','phase','portal_url','service_location','created_at')


def inventory(r, now=None):
    """What an SE needs to pick a workspace: the Infoblox account and the deployments recorded in it (phase and
    expiry, read from the workspace's checkpoints). Never returns secrets, PSKs or cloud resource details."""
    import demo_account, demo_expiry
    now=now or time.time(); p=Path(r.get('path') or BASE/r['workspace'])
    acct=demo_account.load(p) or (r.get('account') if isinstance(r.get('account'),dict) else None)
    deps=[]
    sd=p/'deployment'/'deployment-state'
    try: files=sorted(sd.glob('*.json'),key=lambda f:f.stat().st_mtime,reverse=True)
    except OSError: files=[]
    for f in files:
        try: st=json.loads(f.read_text(encoding='utf-8'))
        except (OSError,ValueError): deps.append({'deployment_id':f.stem,'phase':'unreadable'}); continue
        if not isinstance(st,dict) or st.get('phase') in ('cleaned','aws-cleaned'): continue
        status,exp=demo_expiry.classify(st,now)
        d={k:st.get(k) for k in INVENTORY_FIELDS if st.get(k) is not None}
        d.setdefault('deployment_id',f.stem)
        d.update(expiry=status,expires_at=demo_expiry._iso(exp) if exp else None,
                 hours_left=round((exp-now)/3600,1) if exp else None)
        deps.append(d)
    return {'account':acct,'account_label':demo_account.label(acct) or r.get('customer') or '','deployments':deps}


def list_records():
    data=_registry_data(); out=[]
    for name,r in sorted(data.items()):
        x=public(r); x['status']=container_status(r); x['access_code']=bool(r.get('code_hash'))
        try: x.update(inventory(r))
        except Exception: x.update(account=None,account_label=r.get('customer') or '',deployments=[])
        out.append(x)
    return out
