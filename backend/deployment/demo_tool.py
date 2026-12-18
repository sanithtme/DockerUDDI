#!/usr/bin/env python3
import argparse, hashlib, ipaddress, json, os, re, secrets, socket, string, struct, time, sys, threading, fcntl
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from demo_realm import portal, check_runtime, check_state, describe, realm_for_url
from demo_apikey import ApiKeyError, clean_api_key, key_hint
import demo_locations, demo_allocator
import boto3, requests, yaml
from botocore.exceptions import ClientError

STATE=Path('deployment-state'); SECRETS=Path('.demo-secrets'); PLAN=Path('.pending-plan.json')
MANAGED='Infoblox-Sales-Demo'
RUNTIME_LOCK='runtime'                       # serializes deploy/cleanup within one runtime (workspace)
# Cleanup is deliberately disabled in this candidate until the CSP deletion contract and AWS ownership
# checks are validated live. cleanup_aws() below is kept (and unit-tested) so it can be re-enabled.
CLEANUP_ENABLED=False
CLEANUP_DISABLED_MSG=('Cleanup is disabled in this release: the CSP deletion contract and AWS ownership verification are not yet '
                      'validated. The checkpoint and PSKs are preserved; contact the controller administrator for a reviewed cleanup.')
# Phase lifecycle: planned -> csp-ready -> aws-vpn-ready -> client-ready -> csp-tunnels-updated -> ready | bgp-attention
# Cleanup: aws-cleaned (AWS resources verified deleted, CSP service still present) -> cleaned (everything verified gone).
PHASE_ORDER=['planned','csp-ready','aws-vpn-ready','client-ready','csp-tunnels-updated','ready']
# Where demo traffic runs. controller_container (default): every traffic operation (discovery, DNS, Threat Defense,
# synthetic DHCP) and the READY DNS check run from this runtime on the shared controller, so no EC2 is launched.
# dedicated_client: also launch one EC2 per deployment in the shared subnet (manual dig only; no code uses it).
# The 'client-ready' phase keeps its name for existing checkpoints; it always enables VGW route propagation.
TRAFFIC_MODES=('controller_container','dedicated_client')
def traffic_execution(c,state=None,plan=None):
    """The mode a deployment uses: what its record says (a recorded deployment never switches); a legacy record
    with a client instance is dedicated_client; otherwise platform.traffic_execution (default controller_container)."""
    for rec in (state,plan):
        if rec:
            if rec.get('traffic_execution') in TRAFFIC_MODES: return rec['traffic_execution']
            if rec.get('client_instance_id'): return 'dedicated_client'
    m=(c.get('platform') or {}).get('traffic_execution') or 'controller_container'
    if m not in TRAFFIC_MODES: raise RuntimeError(f"platform.traffic_execution must be one of {', '.join(TRAFFIC_MODES)} (got {m!r})")
    return m
INACTIVE_PHASES={'cleaned','aws-cleaned'}   # not resumable and do not block a new deployment
EXIT_ATTENTION=3                             # deploy stopped in a resumable attention state (e.g. BGP not up)

def cfgload(p):
    with open(p,encoding='utf-8') as f:return yaml.safe_load(f) or {}
def tags(xs): return {x['Key']:x['Value'] for x in xs or []}
def safe(s): return ''.join(c if c.isalnum() or c in '._-' else '-' for c in s)[:48]
def psk():
    a=string.ascii_letters+string.digits+'._'; return 'IbDemo_'+''.join(secrets.choice(a) for _ in range(32))
def new_id(): return 'demo-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())+'-'+secrets.token_hex(3)
def spath(d): return STATE/f'{d}.json'
def kpath(d): return SECRETS/f'{d}.json'

class Progress:
    FRAMES = "|/-\\"
    def __init__(self, message):
        self.message=message; self.stop_event=threading.Event(); self.started=time.time(); self.thread=None
        # Set by a caller whose wait ended without success but without an exception (for example 'TIMED OUT'):
        # the closing line then says so instead of "OK".
        self.outcome=None
    def _run(self):
        i=0
        last_line=-1
        while not self.stop_event.wait(0.2):
            elapsed=int(time.time()-self.started)
            if sys.stdout.isatty():
                sys.stdout.write(f"\r  {self.FRAMES[i % len(self.FRAMES)]} {self.message}  elapsed={elapsed}s")
                sys.stdout.flush(); i+=1
            elif elapsed and elapsed % 10 == 0 and elapsed != last_line:
                print(f"  ... {self.message} elapsed={elapsed}s", flush=True); last_line=elapsed
    def __enter__(self):
        print(f"  > {self.message}")
        self.thread=threading.Thread(target=self._run,daemon=True); self.thread.start()
        return self
    def __exit__(self, exc_type, exc, tb):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=1)
        if sys.stdout.isatty():sys.stdout.write("\r" + " "*100 + "\r")
        elapsed=int(time.time()-self.started)
        if exc_type is not None: print(f"  !! {self.message} ({elapsed}s)")
        elif self.outcome: print(f"  ⚠ {self.outcome}: {self.message} ({elapsed}s)")
        else: print(f"  OK {self.message} ({elapsed}s)")

def ownership_name(depid): return f'Infoblox-Sales-{safe(depid)}-Endpoint'

def endpoint_owned_by(ep,depid):
    if not ep:return False
    expected=ownership_name(depid)
    if ep.get('name')==expected:return True
    tagsets=[ep.get('tags') or {}, (ep.get('universal_service') or {}).get('tags') or {}]
    return any(str(t.get('deployment-id') or t.get('DeploymentId') or '')==depid for t in tagsets)

def ownership_block(ep,depid):
    got=(ep or {}).get('name') or (ep or {}).get('id') or '<unknown endpoint>'
    raise RuntimeError(f'OWNERSHIP BLOCK: CSP endpoint {got!r} is not owned by deployment {depid}. Expected {ownership_name(depid)!r}. No CSP modification was attempted.')
def _atomic_write(p,text):
    """Write text to p atomically with mode 0600 (no partially written checkpoints)."""
    tmp=p.with_name(f'.{p.name}.{os.getpid()}.tmp')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            f.write(text); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:
        if tmp.exists(): tmp.unlink()
    os.chmod(p,0o600)
def save(d,x):
    STATE.mkdir(mode=0o700,exist_ok=True)
    _atomic_write(spath(d),json.dumps(x,indent=2))
def load_plan():
    if not PLAN.exists(): return None
    try:
        x=json.loads(PLAN.read_text())
        return x if x.get('deployment_id') else None
    except Exception:
        print(f'WARNING: saved plan {PLAN} is unreadable and will be ignored.',file=sys.stderr); return None
def _rid(x):
    """Normalize a CSP id that may be a bare id or a 'resource/type/<id>' path."""
    return str(x).rstrip('/').split('/')[-1] if x else ''
def load_psks(d,vpn,dry=False):
    x=os.getenv(vpn.get('pre_shared_key_env','IPSEC_PSK'))
    if x:return [x,x]
    if kpath(d).exists(): return json.loads(kpath(d).read_text())['psks']
    out=[psk(),psk()]
    if not dry:
        SECRETS.mkdir(mode=0o700,exist_ok=True); kpath(d).write_text(json.dumps({'psks':out})); os.chmod(kpath(d),0o600)
    return out

class Missing(RuntimeError): pass
_SECRETISH=re.compile(r'[A-Za-z0-9+/=_\-]{20,}')
def _csp_reason(status,body,secrets_=()):
    """A short, redacted reason for a CSP validation error (400/409/422) so a rejected request can be fixed.
    Only the error/message/detail text is used, never other fields (which may echo request values); known
    secrets (API key, PSKs) and any long token-like string are masked; capped at 300 characters."""
    if status not in (400,409,422) or not body: return ''
    try: data=json.loads(body)
    except ValueError: return ''
    out=[]
    def walk(x,depth=0):
        if depth>4 or len(out)>=3: return
        if isinstance(x,dict):
            for k,v in x.items():
                if k.lower() in ('message','error','detail','msg','reason') and isinstance(v,str): out.append(v)
                elif isinstance(v,(dict,list)): walk(v,depth+1)
        elif isinstance(x,list):
            for v in x: walk(v,depth+1)
    walk(data)
    text='; '.join(dict.fromkeys(s.strip() for s in out if s and s.strip()))
    for s in secrets_:
        if s and len(s)>=4: text=text.replace(s,'[redacted]')
    text=_SECRETISH.sub('[redacted]',text)
    return text[:300]
class CSPHTTPError(RuntimeError):
    """Non-2xx CSP response. The body is kept on .body for internal decisions but never put in the
    message, so API responses (which may echo credentials) are not printed or logged. For validation
    errors (400/409/422) only a redacted reason from the error/message fields is added (_csp_reason)."""
    def __init__(self,method,path,status,body='',secrets_=()):
        reason=_csp_reason(status,body,secrets_)
        super().__init__(f'CSP {method} {path}: HTTP {status}'+(f' ({reason})' if reason else '')); self.status=status; self.body=body or ''
class CSP:
    def __init__(self,cfg,depid,new_mode=False):
        key=os.getenv('INFOBLOX_API_KEY')
        if not key: raise RuntimeError('INFOBLOX_API_KEY is not set')
        try: key=clean_api_key(key)
        except ApiKeyError as e: raise RuntimeError(str(e)) from None
        self.cfg=cfg; self.depid=depid; self.new_mode=new_mode; self.base=portal(cfg)
        self.s=requests.Session(); self.s.headers.update({'Authorization':f"{cfg.get('auth_scheme','Token')} {key}",'Accept':'application/json','Content-Type':'application/json'})
    def req(self,m,p,**kw):
        # HTTPS with certificate verification; redirects refused so the API key is never replayed elsewhere.
        r=self.s.request(m,self.base+p,timeout=kw.pop('timeout',60),allow_redirects=False,verify=True,**kw)
        if r.status_code==404 and 'service deployment not found' in r.text.lower(): raise Missing()
        if not 200<=r.status_code<300:
            # Values that must never appear in an error message even if the API echoes them.
            secret_vals=[os.getenv('INFOBLOX_API_KEY','')]
            for c in ((kw.get('json') or {}).get('credentials') or {}).get('create') or []:
                if isinstance(c,dict): secret_vals.append(str(c.get('value') or ''))
            err=CSPHTTPError(m,p,r.status_code,r.text,secret_vals)
            hint=key_hint(os.getenv('INFOBLOX_API_KEY',''))
            if hint and (r.status_code==401 or r.status_code>=500): err.args=(f'{err} {hint}',)
            raise err
        return r.json() if r.text else {}
    def get(self,p): return self.req('GET',p)
    def post(self,p,x): return self.req('POST',p,json=x)
    @staticmethod
    def items(resp):
        """Return (items, complete). Handles list responses under 'results'/'result' and single-object
        'result' responses. complete=False means the response may not list every object, so absence of
        a match cannot be proven from it."""
        for k in ('results','result'):
            v=(resp or {}).get(k)
            if isinstance(v,list): return [x for x in v if isinstance(x,dict)],True
            if isinstance(v,dict): return ([v] if v else []),(not v)
        return [],True
    PAGE=1000
    def list_all(self,path,strict=False):
        """Every object of a CSP list API, paged with _limit/_offset. Returns (items, complete).

        complete=True only when the last page is shorter than the page size and no page repeats, so absence of an
        object can be proven. If the API rejects the paging parameters (HTTP 400) this falls back to one plain GET:
        complete is then assumed (the pre-paging behaviour) unless strict=True, which cleanup uses so it never
        records a service as verified absent from an unprovable list."""
        out=[]; seen=set(); offset=0; sep='&' if '?' in path else '?'
        for _ in range(100):
            try: resp=self.get(f'{path}{sep}_limit={self.PAGE}&_offset={offset}')
            except CSPHTTPError as e:
                if e.status!=400 or offset: raise
                items,complete=self.items(self.get(path))
                print(f'WARNING: {path} does not accept paging parameters; completeness of the {len(items)} listed object(s) '
                      'cannot be proven.',flush=True)
                return items,(complete and not strict)
            items,complete=self.items(resp)
            # A single-object "result" response (an observed shape) lists one object. Discovery has always accepted it
            # as the whole list; cleanup (strict) never treats it as proof that anything else is absent.
            if not complete: return out+items,(not strict)
            keys=[str(x.get('id') or json.dumps(x,sort_keys=True)) for x in items]
            if any(k in seen for k in keys): return out,False      # the API ignored _offset: cannot prove completeness
            seen.update(keys); out+=items
            if len(items)<self.PAGE: return out,True
            offset+=len(items)
        return out,False
    def owned_endpoint(self,strict=False):
        """Exactly the endpoint owned by this deployment (by name/tag), never 'the first one'."""
        items,complete=self.list_all('/api/universalinfra/v1/endpoints',strict=strict)
        owned=[e for e in items if endpoint_owned_by(e,self.depid)]
        if len(owned)>1:
            raise RuntimeError(f'AMBIGUOUS CSP STATE: {len(owned)} endpoints claim deployment {self.depid}. No CSP modification was attempted.')
        if owned: return owned[0],complete
        # Observed live (2026-12-10, large tenant): an existing endpoint missing from the endpoint list although
        # readable by ID. Fall back to this deployment's own access location (exact site name) and read its endpoint
        # by ID; adopt it only if the name/tag proves ownership.
        ep=self._endpoint_via_site()
        if ep: print(f"  NOTE: endpoint {ep.get('name')!r} was not in the endpoint list; found through its access location.",flush=True)
        return ep,complete
    def _endpoint_via_site(self):
        site=f'Infoblox-Sales-{safe(self.depid)}-SITE'
        try: als,_=self.list_all('/api/universalinfra/v1/accesslocations')
        except CSPHTTPError: return None
        ids={_rid(a.get('endpoint_id')) for a in als if a.get('name')==site and a.get('endpoint_id')}
        if len(ids)>1:
            raise RuntimeError(f'AMBIGUOUS CSP STATE: access location {site!r} points at {len(ids)} endpoints. No CSP modification was attempted.')
        if not ids: return None
        try: resp=self.get('/api/universalinfra/v1/endpoints/'+ids.pop())
        except (CSPHTTPError,Missing): return None
        ep=resp.get('result') if isinstance((resp or {}).get('result'),dict) else resp
        return ep if isinstance(ep,dict) and endpoint_owned_by(ep,self.depid) else None
    def owned_access_location(self,ep):
        items,_=self.list_all('/api/universalinfra/v1/accesslocations')
        site=f'Infoblox-Sales-{safe(self.depid)}-SITE'; epid=_rid((ep or {}).get('id'))
        # Attached to the owned endpoint, or carrying this deployment's site name and not attached to any other endpoint.
        m=[a for a in items if (epid and _rid(a.get('endpoint_id'))==epid) or (a.get('name')==site and not a.get('endpoint_id'))]
        if len(m)>1:
            raise RuntimeError(f'AMBIGUOUS CSP STATE: {len(m)} access locations match deployment {self.depid}. No CSP modification was attempted.')
        return m[0] if m else None
    def discover(self,allow_partial=False):
        ep,complete=self.owned_endpoint()
        if not ep and not complete:
            raise RuntimeError(f'CSP endpoint list for deployment {self.depid} could not be read completely, so its absence cannot be '
                               'proven. No NIOS-XaaS service was created; retry later.')
        if not ep: raise Missing()
        al=self.owned_access_location(ep)
        if not al and not allow_partial: raise RuntimeError('NIOS-XaaS endpoint exists but Cloud VPN access location is not ready')
        return ep,al,(ep.get('cnames') or [])
    def policy(self,name):
        xs=self.get('/api/atcfw/v1/security_policies?_fields=id,name,is_default').get('results',[])
        if name:
            for x in xs:
                if x.get('name')==name:return str(x['id'])
            avail=', '.join(sorted(str(x.get('name')) for x in xs)) or 'none'
            raise RuntimeError(f'Threat Defense security policy {name!r} was not found in this tenant (available: {avail}). Set services.security_policy to an existing policy.')
        for x in xs:
            if x.get('is_default'):return str(x['id'])
        raise RuntimeError('No default Threat Defense security policy found; set services.security_policy explicitly.')
    def payload(self,region,vpn,psks,svc):
        cidrs=vpn['tunnel_inside_cidrs']; neigh=[str(next(ipaddress.ip_network(c).hosts())) for c in cidrs]
        name=f'Infoblox-Sales-{safe(self.depid)}'; creds=[f'{name}-psk1',f'{name}-psk2']
        caps=[{'type':'dns'}]
        return {'universal_service':{'operation':'CREATE','name':name,'capabilities':caps,'tags':{'managed-by':MANAGED,'deployment-id':self.depid}},
        'access_locations':{'create':[{'endpoint_id':'ref_ep','id':'ref_al','routing_type':'dynamic','type':'Cloud VPN','name':f'{name}-SITE','cloud_type':'AWS','cloud_region':region,'lan_subnets':[],'tunnel_configs':[
          {'name':'Pri','physical_tunnels':[{'path':'primary','credential_id':'ref_c1','index':0,'access_ip':'1.1.1.1','bgp_configs':[{'asn':str(vpn.get('aws_bgp_asn',64512)),'hop_limit':2,'neighbour_ips':[neigh[0]]}]}]},
          {'name':'Sec','physical_tunnels':[{'path':'secondary','credential_id':'ref_c2','index':0,'access_ip':'1.2.3.4','bgp_configs':[{'asn':str(vpn.get('aws_bgp_asn',64512)),'hop_limit':2,'neighbour_ips':[neigh[1]]}]}]}]}],'update':[],'delete':[]},
        'endpoints':{'create':[{'id':'ref_ep','name':f'{name}-Endpoint','size':self.cfg.get('endpoint_size','S'),'service_location':self.cfg['service_location'],'service_ip':svc['dns'],'neighbour_ips':svc['neighbours'],'preferred_provider':'AWS','routing_type':'dynamic','routing_config':{'bgp_config':{'asn':str(vpn.get('customer_gateway_asn',65500)),'hold_down':90,'keep_alive':30}}}],'update':[]},
        'credentials':{'create':[{'id':'ref_c1','type':'psk','name':creds[0],'value':psks[0],'cred_data':{}},{'id':'ref_c2','type':'psk','name':creds[1],'value':psks[1],'cred_data':{}}],'update':[]},'locations':{'create':[],'update':[]}}
    def ensure(self,region,vpn,psks,svc,dry=False,on_created=None):
        # Always look for this deployment's own endpoint first (exact name/tag match; unrelated services are
        # ignored), also for a new deployment: a retried plan must never POST a second universal service.
        provisioning=False
        try:
            ep,al,ips=self.discover(allow_partial=True)
            if ep and not endpoint_owned_by(ep,self.depid): ownership_block(ep,self.depid)
            if al and len(ips)>=2:return ep,al,ips[:2],False
            provisioning=True   # owned endpoint exists but is not ready yet: wait for it, never re-create
        except Missing: pass
        if dry:
            if provisioning: print(f"PLAN CSP: owned NIOS-XaaS endpoint {ownership_name(self.depid)!r} exists and is still provisioning; resume would wait for it")
            else: print(f"PLAN CSP: create NIOS-XaaS at {self.cfg['service_location']} DNS={svc['dns']} neighbours={','.join(svc['neighbours'])}")
            return {'service_ip':svc['dns']},None,['<pop1>','<pop2>'],True
        if provisioning:
            print(f"  NOTE: owned NIOS-XaaS endpoint {ownership_name(self.depid)!r} is still provisioning; waiting for it instead of creating another.",flush=True)
        else:
            x=self.payload(region,vpn,psks,svc)
            try:self.post('/api/universalinfra/v1/consolidated/configure',x)
            except CSPHTTPError as e:
                if 'duplicate key name' not in e.body.lower():raise
                suf=secrets.token_hex(3)
                for c in x['credentials']['create']: c['name']+='-'+suf
                self.post('/api/universalinfra/v1/consolidated/configure',x)
            # Record the CREATE before the long provisioning wait: an interrupted run must resume as "created", never POST again.
            if on_created:
                try: ep0,_=self.owned_endpoint()
                except Exception: ep0=None
                on_created(ep0)
        deadline=time.time()+int(self.cfg.get('provision_timeout_seconds',900)); why=last=None
        while time.time()<deadline:
            # Say what is still missing whenever it changes; errors are reported (redacted), never swallowed silently.
            try:
                ep,al,ips=self.discover(allow_partial=True)
                if al and len(ips)>=2:return ep,al,ips[:2],True
                why=(f"endpoint {ep.get('name')!r} listed with {len(ips)}/2 Cloud Service IPs"
                     +('' if al else f"; access location 'Infoblox-Sales-{safe(self.depid)}-SITE' not matched to it"))
            except Missing: why='endpoint not listed yet'
            except RuntimeError as e:
                if 'AMBIGUOUS' in str(e): raise
                why=f'poll failed: {e}'
            if why!=last: print(f'  waiting: {why}',flush=True); last=why
            time.sleep(int(self.cfg.get('poll_interval_seconds',20)))
        raise RuntimeError(f'Timed out waiting for NIOS-XaaS/Cloud Service IPs (last state: {why})')
    def update(self,ep,al,outside_ips,services,tunnel_cidrs=None):
        if not endpoint_owned_by(ep,self.depid): ownership_block(ep,self.depid)
        if not al: raise RuntimeError('CSP access location is missing; refusing tunnel update')
        tcs=al.get('tunnel_configs') or []
        def pick(name,path):
            # Match the tunnel config created by payload() ('Pri'/'Sec'), else by physical path. Never by position.
            m=[t for t in tcs if t.get('name')==name] or [t for t in tcs if any(p.get('path')==path for p in t.get('physical_tunnels') or [])]
            if len(m)!=1: raise RuntimeError(f'Cannot identify the {path} CSP tunnel configuration exactly ({len(m)} matches); refusing tunnel update')
            phys=[p for p in m[0].get('physical_tunnels') or [] if p.get('path')==path] or (m[0].get('physical_tunnels') or [])[:1]
            if len(phys)!=1: raise RuntimeError(f'Cannot identify the {path} physical tunnel exactly; refusing tunnel update')
            return m[0],phys[0]
        (pri,pp),(sec,sp)=pick('Pri','primary'),pick('Sec','secondary')
        alc={'endpoint_id':ep['id'].split('/')[-1],'id':al['id'].split('/')[-1],'routing_type':'dynamic','type':'Cloud VPN','name':al['name'],'cloud_type':al['cloud_type'],'cloud_region':al['cloud_region'],'lan_subnets':[],'tunnel_configs':[]}
        for idx,(t,p,ip) in enumerate(((pri,pp,outside_ips[0]),(sec,sp,outside_ips[1]))):
            b=p['bgp_configs'][0]
            bg={'id':b['id'],'asn':b.get('asn',64512),'hop_limit':b.get('hop_limit',2)}
            if tunnel_cidrs:
                bg['cloud_cidr']=tunnel_cidrs[idx]
            elif 'cloud_cidr' in b:
                bg['cloud_cidr']=b['cloud_cidr']
            alc['tunnel_configs'].append({'id':t['id'],'name':t['name'],'physical_tunnels':[{'path':p['path'],'credential_id':p['credential_id'],'index':0,'access_ip':ip,'bgp_configs':[bg]}]})
        caps=[]
        if services.get('dns_enabled',True):caps.append({'type':'dns','profile_id':''})
        if services.get('dhcp_enabled',True):caps.append({'type':'dhcp','profile_id':''})
        if services.get('threat_defense_enabled',True):caps.append({'type':'dfp','profile_id':self.policy(services.get('security_policy'))})
        # Keep ownership: the universal service keeps the tags CREATE gave it, the endpoint keeps whatever tags it has,
        # and the service keeps its current name when the API reports it (never renamed silently).
        us=ep.get('universal_service') or {}
        e={k:ep[k] for k in ('name','size','service_location','service_ip','neighbour_ips','preferred_provider','routing_type','routing_config') if k in ep};e['id']=ep['id'].split('/')[-1];e['tags']=dict(ep.get('tags') or {})
        us_tags={**(us.get('tags') or {}),'managed-by':MANAGED,'deployment-id':self.depid}
        p={'universal_service':{'operation':'UPDATE','id':ep['universal_service_id'],'name':us.get('name') or ep.get('name','Sales-Demo'),'description':us.get('description',''),'capabilities':caps,'tags':us_tags},'access_locations':{'create':[],'update':[alc],'delete':[]},'endpoints':{'create':[],'update':[e],'delete':[]},'credentials':{'create':[],'update':[]},'locations':{'create':[],'update':[]}}
        self.post('/api/universalinfra/v1/consolidated/configure',p)

class Platform:
    def __init__(self,cfg,vpn):
        self.cfg=cfg; self.vpn=vpn; self.region=cfg['aws_region']; self.s=boto3.Session(region_name=self.region); self.ec2=self.s.client('ec2'); self.sts=self.s.client('sts')
    def used_service_networks(self):
        used=set()
        # AWS tags are the shared inventory. CGWs are tenant-specific and survive for the life of a deployment.
        for x in self.ec2.describe_customer_gateways(Filters=[{'Name':'tag:ManagedBy','Values':[MANAGED]}]).get('CustomerGateways',[]):
            if x.get('State')=='deleted': continue
            n=tags(x.get('Tags')).get('ServiceNetwork')
            if n: used.add(n)
        # Dedicated clients carry the same tag and make inventory visible even during later deployment phases.
        rs=self.ec2.describe_instances(Filters=[{'Name':'tag:ManagedBy','Values':[MANAGED]},{'Name':'instance-state-name','Values':['pending','running','stopping','stopped']}]).get('Reservations',[])
        for r in rs:
            for x in r.get('Instances',[]):
                n=tags(x.get('Tags')).get('ServiceNetwork')
                if n: used.add(n)
        for st in reserved_states():
            n=(st.get('service_network') or {}).get('cidr')
            if n: used.add(n)
        return used
    def reserve_service(self,depid,dry=False,planned=None):
        if planned:
            return planned
        pool=ipaddress.ip_network(self.cfg['service_network_pool']['cidr']); prefix=int(self.cfg['service_network_pool'].get('prefix',24)); used=self.used_service_networks()
        for n in pool.subnets(new_prefix=prefix):
            if str(n) in used: continue
            hs=list(n.hosts()); return {'cidr':str(n),'dns':str(hs[2]),'neighbours':[str(hs[3]),str(hs[4])]}
        raise RuntimeError('No free NIOS-X service network in platform pool')
    def used_tunnel_cidrs(self):
        used=set()
        # AWS is authoritative for tunnel-inside CIDRs already allocated on this account/region.
        for x in self.ec2.describe_vpn_connections().get('VpnConnections',[]):
            if x.get('State')=='deleted': continue
            for t in (x.get('Options',{}).get('TunnelOptions') or []):
                c=t.get('TunnelInsideCidr')
                if c: used.add(str(ipaddress.ip_network(c,strict=False)))
        # Persisted state protects allocations while a deployment is being retried.
        for st in reserved_states():
            for c in st.get('tunnel_inside_cidrs',[]) or []:
                if c: used.add(str(ipaddress.ip_network(c,strict=False)))
        return used
    def revalidate_plan(self,depid,svc,tunnels):
        """Refuse a saved plan whose networks were taken after it was made.

        A dry-run plan is visible only to its own runtime. Deployments in every realm share this AWS account, VPC and VGW,
        so a /24 or tunnel /30 reused by another deployment would put overlapping BGP routes on the shared route table."""
        taken=[]
        if svc and svc.get('cidr') in self.used_service_networks(): taken.append(f"service network {svc['cidr']}")
        used=self.used_tunnel_cidrs()
        taken+=[f'tunnel CIDR {c}' for c in (tunnels or []) if c in used]
        if taken:
            raise RuntimeError(f"Saved plan {depid} is stale: {', '.join(taken)} now in use by another deployment "
                               '(deployments in every Infoblox realm share this AWS account). No changes were made. '
                               'Discard the plan and plan again (demo deploy --dry-run --new).')
    def reserve_tunnel_cidrs(self,depid,planned=None,count=2):
        if planned and len(planned)>=count:
            return planned[:count]
        used=self.used_tunnel_cidrs(); out=[]
        # Keep allocations in AWS's 169.254/16 link-local space and on /30 boundaries.
        # Start at the reference lab range (third octet 21) and skip anything already in use.
        for third in range(21,255):
            c=f'169.254.{third}.0/30'
            n=str(ipaddress.ip_network(c,strict=False))
            if n in used or n in out: continue
            out.append(n)
            if len(out)==count:return out
        raise RuntimeError('No free AWS VPN tunnel inside /30 CIDRs found in allocation pool')
    def shared(self,dry=False):
        c=self.cfg['shared_vpc']; name=c.get('name',MANAGED)
        xs=self.ec2.describe_vpcs(Filters=[{'Name':'tag:Name','Values':[name]},{'Name':'tag:ManagedBy','Values':[MANAGED]}]).get('Vpcs',[])
        if not xs:
            # Also adopt an existing VPC with the configured CIDR; tag it so future discovery is deterministic.
            xs=self.ec2.describe_vpcs(Filters=[{'Name':'cidr-block','Values':[c['cidr']]}]).get('Vpcs',[])
        if xs: vid=xs[0]['VpcId']
        elif dry: return {'vpc_id':'<new-shared-vpc>','subnet_id':'<new-shared-subnet>','route_table_ids':['<new-shared-rt>']}
        else:
            t=[{'Key':'Name','Value':name},{'Key':'ManagedBy','Value':MANAGED},{'Key':'Platform','Value':'shared'}]; vid=self.ec2.create_vpc(CidrBlock=c['cidr'],TagSpecifications=[{'ResourceType':'vpc','Tags':t}])['Vpc']['VpcId']; self.ec2.get_waiter('vpc_available').wait(VpcIds=[vid]); self.ec2.modify_vpc_attribute(VpcId=vid,EnableDnsSupport={'Value':True}); self.ec2.modify_vpc_attribute(VpcId=vid,EnableDnsHostnames={'Value':True})
        subs=self.ec2.describe_subnets(Filters=[{'Name':'vpc-id','Values':[vid]},{'Name':'tag:Platform','Values':['shared-client']}]).get('Subnets',[])
        if not subs:
            subs=self.ec2.describe_subnets(Filters=[{'Name':'vpc-id','Values':[vid]},{'Name':'cidr-block','Values':[c['client_subnet_cidr']]}]).get('Subnets',[])
        if subs: sid=subs[0]['SubnetId']
        elif dry: sid='<new-shared-subnet>'
        else:
            t=[{'Key':'ManagedBy','Value':MANAGED},{'Key':'Platform','Value':'shared-client'}]; sid=self.ec2.create_subnet(VpcId=vid,CidrBlock=c['client_subnet_cidr'],TagSpecifications=[{'ResourceType':'subnet','Tags':t}])['Subnet']['SubnetId']; self.ec2.modify_subnet_attribute(SubnetId=sid,MapPublicIpOnLaunch={'Value':True})
        # Prefer the route table explicitly associated with the selected subnet.
        rts=[] if sid.startswith('<') else self.ec2.describe_route_tables(Filters=[{'Name':'association.subnet-id','Values':[sid]}]).get('RouteTables',[])
        if not rts:
            rts=self.ec2.describe_route_tables(Filters=[{'Name':'vpc-id','Values':[vid]},{'Name':'tag:Platform','Values':['shared-client']}]).get('RouteTables',[])
        if not rts and not sid.startswith('<'):
            # If the subnet uses the VPC main route table, discover that rather than creating a duplicate.
            rts=self.ec2.describe_route_tables(Filters=[{'Name':'vpc-id','Values':[vid]},{'Name':'association.main','Values':['true']}]).get('RouteTables',[])
        if rts: rt=rts[0]['RouteTableId']
        elif dry: rt='<new-shared-rt>'
        else:
            igs=self.ec2.describe_internet_gateways(Filters=[{'Name':'attachment.vpc-id','Values':[vid]}]).get('InternetGateways',[])
            if igs: igw=igs[0]['InternetGatewayId']
            else: igw=self.ec2.create_internet_gateway(TagSpecifications=[{'ResourceType':'internet-gateway','Tags':[{'Key':'ManagedBy','Value':MANAGED}]}])['InternetGateway']['InternetGatewayId']; self.ec2.attach_internet_gateway(InternetGatewayId=igw,VpcId=vid)
            rt=self.ec2.create_route_table(VpcId=vid,TagSpecifications=[{'ResourceType':'route-table','Tags':[{'Key':'ManagedBy','Value':MANAGED},{'Key':'Platform','Value':'shared-client'}]}])['RouteTable']['RouteTableId']; self.ec2.create_route(RouteTableId=rt,DestinationCidrBlock='0.0.0.0/0',GatewayId=igw); self.ec2.associate_route_table(RouteTableId=rt,SubnetId=sid)
        if not dry and xs:
            try:self.ec2.create_tags(Resources=[vid,sid,rt],Tags=[{'Key':'ManagedBy','Value':MANAGED}])
            except ClientError:pass
        return {'vpc_id':vid,'subnet_id':sid,'route_table_ids':[rt]}

class AWS:
    def __init__(self,p,vpn,env): self.p=p;self.vpn_cfg=vpn;self.env=env;self.ec2=p.ec2;self.region=p.region
    def vgw(self,dry=False):
        vid=self.env['vpc_id']; xs=self.ec2.describe_vpn_gateways(Filters=[{'Name':'attachment.vpc-id','Values':[vid]}]).get('VpnGateways',[])
        for x in xs:
            if x.get('State')!='deleted' and tags(x.get('Tags')).get('ManagedBy')==MANAGED:return x['VpnGatewayId']
        if dry:return '<new-vgw>'
        if not os.environ.get('INFOBLOX_DEMO_ADMIN_BOOTSTRAP'):
            raise RuntimeError('No managed VGW is attached to the shared VPC. The controller administrator attaches it once '
                               '(INFOBLOX_DEMO_ADMIN_BOOTSTRAP=1). No changes were made.')
        g=self.ec2.create_vpn_gateway(Type='ipsec.1',AmazonSideAsn=int(self.vpn_cfg.get('aws_bgp_asn',64512)),TagSpecifications=[{'ResourceType':'vpn-gateway','Tags':[{'Key':'ManagedBy','Value':MANAGED},{'Key':'Platform','Value':'shared'}]}])['VpnGateway']['VpnGatewayId'];time.sleep(8);self.ec2.attach_vpn_gateway(VpnGatewayId=g,VpcId=vid)
        for _ in range(36):
            x=self.ec2.describe_vpn_gateways(VpnGatewayIds=[g])['VpnGateways'][0]
            if any(a.get('VpcId')==vid and a.get('State')=='attached' for a in x.get('VpcAttachments',[])):return g
            time.sleep(5)
        raise RuntimeError('VGW attachment timeout')
    def cgw(self,ip,depid,dry=False):
        for x in self.ec2.describe_customer_gateways(Filters=[{'Name':'ip-address','Values':[ip]}]).get('CustomerGateways',[]):
            if x.get('State')!='deleted' and tags(x.get('Tags')).get('DeploymentId')==depid:return x['CustomerGatewayId']
        if dry:return '<new-cgw>'
        return self.ec2.create_customer_gateway(BgpAsn=int(self.vpn_cfg.get('customer_gateway_asn',65500)),PublicIp=ip,Type='ipsec.1',TagSpecifications=[{'ResourceType':'customer-gateway','Tags':[{'Key':'ManagedBy','Value':MANAGED},{'Key':'DeploymentId','Value':depid},{'Key':'ServiceNetwork','Value':self.env['service_network']},{'Key':'Owner','Value':os.environ.get('INFOBLOX_DEMO_OWNER',os.environ.get('USER','unknown'))}]}])['CustomerGateway']['CustomerGatewayId']
    def vpn(self,cgw,vgw,cidr,key,depid,i,dry=False):
        # Resume/reconcile by deployment ownership first. POP IP changes can create a new
        # CGW, but an existing VPN for this deployment/tunnel must never be recreated.
        owned=self.ec2.describe_vpn_connections(Filters=[{'Name':'tag:DeploymentId','Values':[depid]}]).get('VpnConnections',[])
        expected_name=f'{depid}-vpn{i}'
        want=str(ipaddress.ip_network(cidr,strict=False))
        def cidrs(x): return {str(ipaddress.ip_network(z['TunnelInsideCidr'],strict=False)) for z in (x.get('Options') or {}).get('TunnelOptions') or [] if z.get('TunnelInsideCidr')}
        def verified(x,why):
            # A deployment-owned VPN is reused only if it is attached to the expected CGW/VGW and carries the
            # selected inside CIDR. Anything else (e.g. PoP IP changed => new CGW) needs a human decision.
            bad=[]
            if x.get('CustomerGatewayId')!=cgw: bad.append(f"customer gateway {x.get('CustomerGatewayId')} (expected {cgw})")
            if x.get('VpnGatewayId')!=vgw: bad.append(f"VGW {x.get('VpnGatewayId')} (expected {vgw})")
            if cidrs(x) and want not in cidrs(x): bad.append(f"inside CIDRs {', '.join(sorted(cidrs(x)))} (expected {want})")
            if bad: raise RuntimeError(f"RECONCILIATION BLOCKED: existing VPN {x['VpnConnectionId']} ({why}) does not match this deployment's configuration: {'; '.join(bad)}. No VPN was modified or created.")
            return x['VpnConnectionId']
        candidates=[]
        for x in owned:
            if x.get('State')=='deleted': continue
            t=tags(x.get('Tags'))
            if t.get('ManagedBy')!=MANAGED: continue
            if t.get('Name')==expected_name: return verified(x,f'Name={expected_name}')
            candidates.append(x)
        # Legacy deployments may not have a Name/Owner tag. Match the saved tunnel CIDR.
        for x in candidates:
            if want in cidrs(x): return verified(x,f'inside CIDR {want}')
        # (Removed: positional vpn1/vpn2 reuse by sorted VPN id. An untagged deployment VPN whose
        # inside CIDR cannot be verified is never adopted; it falls through to the exact CGW/VGW check.)
        # Backward-compatible exact CGW/VGW lookup.
        for x in self.ec2.describe_vpn_connections(Filters=[{'Name':'customer-gateway-id','Values':[cgw]},{'Name':'vpn-gateway-id','Values':[vgw]}]).get('VpnConnections',[]):
            t=tags(x.get('Tags'))
            if x.get('State')!='deleted' and t.get('DeploymentId')==depid and t.get('ManagedBy')==MANAGED:return verified(x,'customer gateway/VGW lookup')
        if dry:return '<new-vpn>'
        for attempt in range(4):
            try:return self.ec2.create_vpn_connection(CustomerGatewayId=cgw,VpnGatewayId=vgw,Type='ipsec.1',Options={'StaticRoutesOnly':False,'TunnelOptions':[{'TunnelInsideCidr':cidr,'PreSharedKey':key,'StartupAction':'start'}]},TagSpecifications=[{'ResourceType':'vpn-connection','Tags':[{'Key':'ManagedBy','Value':MANAGED},{'Key':'DeploymentId','Value':depid},{'Key':'Name','Value':expected_name},{'Key':'Owner','Value':os.environ.get('INFOBLOX_DEMO_OWNER',os.environ.get('USER','unknown'))}]}])['VpnConnection']['VpnConnectionId']
            except ClientError as e:
                code=e.response.get('Error',{}).get('Code')
                if code=='InvalidCidr.InUse':
                    # Rediscover before failing: same deployment => reuse; foreign/unknown => block safely.
                    again=self.ec2.describe_vpn_connections(Filters=[{'Name':'tag:DeploymentId','Values':[depid]}]).get('VpnConnections',[])
                    for x in again:
                        if x.get('State')!='deleted' and tags(x.get('Tags')).get('ManagedBy')==MANAGED:
                            if tags(x.get('Tags')).get('Name')==expected_name:return verified(x,f'Name={expected_name} after InvalidCidr.InUse')
                    raise RuntimeError(f'RECONCILIATION BLOCKED: tunnel CIDR {cidr} is already in use and no matching deployment-owned VPN could be verified. No duplicate VPN was created.') from None
                if code!='InvalidVpnGatewayID.NotFound' or attempt==3:raise
                time.sleep(15)
    @staticmethod
    def selected_tunnel(vpn,cidr):
        """The tunnel option this deployment configured (matched by inside CIDR), not TunnelOptions[0]."""
        ts=(vpn.get('Options') or {}).get('TunnelOptions') or []
        want=str(ipaddress.ip_network(cidr,strict=False)) if cidr else None
        m=[t for t in ts if want and t.get('TunnelInsideCidr') and str(ipaddress.ip_network(t['TunnelInsideCidr'],strict=False))==want]
        if len(m)==1: return m[0]
        if not any(t.get('TunnelInsideCidr') for t in ts) and len(ts)>=1:
            print(f"WARNING: AWS did not report tunnel inside CIDRs for {vpn.get('VpnConnectionId')}; using the first tunnel option.",flush=True)
            return ts[0]
        return None
    def outside(self,v,cidr=None):
        for _ in range(36):
            x=self.ec2.describe_vpn_connections(VpnConnectionIds=[v])['VpnConnections'][0]
            t=self.selected_tunnel(x,cidr)
            if t and t.get('OutsideIpAddress'):return t['OutsideIpAddress']
            time.sleep(5)
        raise RuntimeError(f'VPN outside IP timeout for {v} (selected inside CIDR {cidr})')
    def telemetry(self,vpns,outside_ips):
        """Telemetry for the selected tunnel of each VPN, matched by outside IP (never VgwTelemetry[0])."""
        out=[]
        for v,ip in zip(vpns,outside_ips):
            x=self.ec2.describe_vpn_connections(VpnConnectionIds=[v])['VpnConnections'][0]
            m=[t for t in x.get('VgwTelemetry') or [] if t.get('OutsideIpAddress')==ip]
            t=m[0] if len(m)==1 else {}
            out.append({'vpn':v,'outside_ip':ip,'status':t.get('Status') or 'UNKNOWN','routes':int(t.get('AcceptedRouteCount',0) or 0),
                        'message':t.get('StatusMessage') or ('selected tunnel not reported by AWS' if not m else ''),
                        'observed_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())})
        return out
    @staticmethod
    def bgp_ready(telemetry):
        return bool(telemetry) and all(t.get('status')=='UP' and int(t.get('routes') or 0)>=1 for t in telemetry)
    def wait_bgp(self,vpns,outside_ips,timeout=600,on_poll=None,interval=15):
        """Poll until every selected tunnel is UP with >=1 accepted route. Returns (ready, last_telemetry)."""
        deadline=time.time()+timeout; tel=[]
        while True:
            tel=self.telemetry(vpns,outside_ips)
            if on_poll: on_poll(tel)
            if self.bgp_ready(tel): return True,tel
            if time.time()>=deadline: return False,tel
            time.sleep(interval)
    def propagate(self,vgw,dry=False):
        for rt in self.env['route_table_ids']:
            if dry:print('PLAN route propagation:',rt);continue
            x=self.ec2.describe_route_tables(RouteTableIds=[rt])['RouteTables'][0]
            if not any(z.get('GatewayId')==vgw for z in x.get('PropagatingVgws',[])):self.ec2.enable_vgw_route_propagation(RouteTableId=rt,GatewayId=vgw)
    def service_routes(self,vgw,service_ip):
        """Live check that every shared route table propagates from the VGW and has an active route to the service IP
        through it. Returns (ok, detail)."""
        ip=ipaddress.ip_address(service_ip); bad=[]
        for rt in self.env['route_table_ids']:
            x=self.ec2.describe_route_tables(RouteTableIds=[rt])['RouteTables'][0]
            if not any(z.get('GatewayId')==vgw for z in x.get('PropagatingVgws',[])):
                bad.append(f'{rt}: route propagation from {vgw} is not enabled'); continue
            via=[r for r in x.get('Routes',[]) if r.get('GatewayId')==vgw and r.get('State','active')=='active' and r.get('DestinationCidrBlock')
                 and ip in ipaddress.ip_network(r['DestinationCidrBlock'],strict=False)]
            if not via: bad.append(f'{rt}: no active route to {service_ip} via {vgw}')
        return (not bad), ('; '.join(bad) if bad else f'{len(self.env["route_table_ids"])} route table(s) route {service_ip} via {vgw}')
    def client_sg(self,depid):
        """The demo client's security group: reused when it already exists for this deployment (a retry after a partial
        run), created tagged in one call otherwise. A same-named group owned by anything else blocks."""
        name=f'{depid}-client'
        xs=self.ec2.describe_security_groups(Filters=[{'Name':'group-name','Values':[name]},{'Name':'vpc-id','Values':[self.env['vpc_id']]}]).get('SecurityGroups',[])
        for x in xs:
            t=tags(x.get('Tags'))
            if t.get('DeploymentId')==depid and t.get('ManagedBy')==MANAGED: return x['GroupId']
            raise RuntimeError(f"RECONCILIATION BLOCKED: security group {x['GroupId']} named {name} is not tagged for this deployment. No instance was created.")
        t=[{'Key':'ManagedBy','Value':MANAGED},{'Key':'DeploymentId','Value':depid},{'Key':'Owner','Value':os.environ.get('INFOBLOX_DEMO_OWNER',os.environ.get('USER','unknown'))}]
        return self.ec2.create_security_group(GroupName=name,Description='Infoblox Sales demo client',VpcId=self.env['vpc_id'],
                                              TagSpecifications=[{'ResourceType':'security-group','Tags':t}])['GroupId']
    def client(self,depid,dns,dry=False):
        xs=self.ec2.describe_instances(Filters=[{'Name':'tag:DeploymentId','Values':[depid]},{'Name':'tag:ManagedBy','Values':[MANAGED]},
                                                {'Name':'instance-state-name','Values':['pending','running','stopping','stopped']}]).get('Reservations',[])
        found=[i for r in xs for i in r.get('Instances',[])]
        if len(found)>1:
            raise RuntimeError(f"RECONCILIATION BLOCKED: {len(found)} demo clients are tagged for {depid} ({', '.join(i['InstanceId'] for i in found)}). No instance was created or changed.")
        if found:
            inst=found[0]; state=(inst.get('State') or {}).get('Name')
            if state in ('stopping','stopped') and not dry:
                # Our own client was stopped (for example, by a cost policy): start it again rather than creating another.
                if state=='stopping': self.ec2.get_waiter('instance_stopped').wait(InstanceIds=[inst['InstanceId']])
                self.ec2.start_instances(InstanceIds=[inst['InstanceId']])
            return inst['InstanceId']
        if dry:return '<new-client>'
        sg=self.client_sg(depid)
        ami=self.p.s.client('ssm').get_parameter(Name='/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64')['Parameter']['Value'];profile=self.p.cfg.get('client_instance_profile_name')
        ud=f'''#!/bin/bash\ndnf install -y bind-utils jq\ncat >/usr/local/bin/ibdig <<'EOF'\n#!/bin/bash\nexec dig @{dns} "$@"\nEOF\nchmod +x /usr/local/bin/ibdig\necho "NIOS-XaaS DNS: {dns} (use: ibdig example.com)" >/etc/motd\n'''
        kw={'ImageId':ami,'InstanceType':self.p.cfg.get('client_instance_type','t3.micro'),'SubnetId':self.env['subnet_id'],'SecurityGroupIds':[sg],'MinCount':1,'MaxCount':1,'UserData':ud,'TagSpecifications':[{'ResourceType':'instance','Tags':[{'Key':'ManagedBy','Value':MANAGED},{'Key':'DeploymentId','Value':depid},{'Key':'ServiceNetwork','Value':self.env['service_network']},{'Key':'Name','Value':f'{depid}-client'},{'Key':'Owner','Value':os.environ.get('INFOBLOX_DEMO_OWNER',os.environ.get('USER','unknown'))}]}]}
        if profile:kw['IamInstanceProfile']={'Name':profile}
        iid=self.ec2.run_instances(**kw)['Instances'][0]['InstanceId'];return iid

def validate(c):
    for k in ('platform','infoblox','vpn','services'):
        if k not in c:raise RuntimeError(f'Missing config section {k}')
    traffic_execution(c)      # rejects an unknown platform.traffic_execution
    if not c['platform'].get('aws_region'):raise RuntimeError('platform.aws_region required')
    if not c['infoblox'].get('service_location'):raise RuntimeError('infoblox.service_location required')
    check_runtime(c['infoblox'])   # supported portal, consistent realm/base_url, matches the runtime's pinned realm

def _all_states():
    if not STATE.exists():return []
    out=[]
    for p in STATE.glob('*.json'):
        try: out.append(json.loads(p.read_text()))
        except Exception: print(f'WARNING: deployment state {p} is unreadable and was skipped. Inspect it before deploying.',file=sys.stderr)
    return out

def active_states():
    """Resumable deployments: everything except cleaned / aws-cleaned."""
    return [x for x in _all_states() if x.get('phase') not in INACTIVE_PHASES]

def own_active_deployment_id():
    """This workspace's active deployment ID, or None when there is none or the records are ambiguous. doctor uses it
    so the shared-VGW room check does not count the deployment's own VPNs (a resume reuses them), as the deploy guard
    already does. Observed live 2026-12-18: without it, a bgp-attention deployment showed 'Deployment blocked'."""
    ids={x.get('deployment_id') for x in active_states() if x.get('deployment_id')}
    return ids.pop() if len(ids)==1 else None

def reserved_states():
    """Deployments whose networks must stay reserved: anything not fully cleaned (a CSP service may still exist)."""
    return [x for x in _all_states() if x.get('phase')!='cleaned']

def _chk(name,state,detail,scope='deployment'):
    return {'name':name,'state':state,'detail':detail,'scope':scope}

def _csp_state(e,required=True):
    """PASS/FAIL/UNVERIFIED for a CSP error. 401 is a rejected key; 403 is access denied, which is not proof that a
    licence is missing; anything else (404, 5xx, network) cannot be judged."""
    st=getattr(e,'status',None)
    if st==401: return 'fail','API key rejected (HTTP 401)'
    if st==403: return ('fail' if required else 'unverified'),'access denied (HTTP 403): the key lacks permission or the tenant is not entitled; the API cannot tell which'
    if st: return 'unverified',f'HTTP {st} from the portal'
    return 'unverified',f'portal not reachable: {type(e).__name__}'

def _dry_run(fn,**kw):
    """EC2 DryRun: proves IAM permission for an action without creating anything."""
    try: fn(DryRun=True,**kw); return 'unverified','dry run returned without the expected DryRunOperation response'
    except ClientError as e:
        code=_aws_code(e)
        if code=='DryRunOperation': return 'pass','permitted'
        if code in ('UnauthorizedOperation','AccessDenied','AccessDeniedException'): return 'fail','not permitted for the controller role'
        return 'unverified',f'could not be checked ({code})'

def _vpn_quotas(p):
    """VPN connection and customer gateway quotas from Service Quotas versus current use. UNVERIFIED when the quota
    cannot be read (no permission, or the quota is not listed under the names searched)."""
    want={'vpn connections per region':'VPN connections','customer gateways per region':'Customer gateways'}; got={}
    try:
        sq=p.s.client('service-quotas')
        for code in ('ec2','vpc'):
            for page in sq.get_paginator('list_service_quotas').paginate(ServiceCode=code):
                for q in page.get('Quotas',[]):
                    n=(q.get('QuotaName') or '').lower()
                    for k,label in want.items():
                        if k in n and label not in got: got[label]=int(q.get('Value') or 0)
    except Exception as e:
        return 'unverified',f'quotas not readable ({_aws_code(e) or type(e).__name__}); grant servicequotas:ListServiceQuotas to check'
    if len(got)<2: return 'unverified','VPN quotas not found in Service Quotas; check them in the AWS console'
    used={'VPN connections':len([x for x in p.ec2.describe_vpn_connections().get('VpnConnections',[]) if x.get('State')!='deleted']),
          'Customer gateways':len([x for x in p.ec2.describe_customer_gateways().get('CustomerGateways',[]) if x.get('State')!='deleted'])}
    short=[f'{k} {used[k]}/{got[k]}' for k in got if used[k]+2>got[k]]
    detail=', '.join(f'{k} {used[k]}/{got[k]}' for k in got)
    return ('fail',f'not enough headroom for 2 more ({", ".join(short)})') if short else ('pass',f'{detail} in use; room for this deployment')

VGW_VPN_DEFAULT_LIMIT=10      # AWS default: Site-to-Site VPN connections per virtual private gateway

def _vgw_vpn_limit(p):
    """Per-VGW VPN connection quota from Service Quotas, else the AWS default. Returns (limit, source)."""
    try:
        sq=p.s.client('service-quotas')
        for code in ('ec2','vpc'):
            for page in sq.get_paginator('list_service_quotas').paginate(ServiceCode=code):
                for q in page.get('Quotas',[]):
                    n=(q.get('QuotaName') or '').lower()
                    if 'vpn connections per' in n and ('vgw' in n or 'virtual private gateway' in n): return int(q.get('Value') or 0),'Service Quotas'
    except Exception:
        pass
    return VGW_VPN_DEFAULT_LIMIT,'AWS default; quota not readable'

def _vgw_vpn_room(p,vgw,depid=None,need=2):
    """Read-only: VPN connections on the shared VGW versus its per-gateway limit. This deployment's own VPNs are not
    counted against it (a resume reuses them). Returns None when it cannot be read, else a dict with ok and detail.
    Only DeploymentId tag values are reported: never VPN options or customer gateway configuration."""
    try:
        xs=[x for x in p.ec2.describe_vpn_connections(Filters=[{'Name':'vpn-gateway-id','Values':[vgw]}]).get('VpnConnections',[])
            if x.get('State')!='deleted' and x.get('VpnGatewayId',vgw)==vgw]
    except Exception:
        return None
    dep=lambda x: tags(x.get('Tags')).get('DeploymentId') or 'untagged'
    own=sum(1 for x in xs if depid and dep(x)==depid); used=len(xs)-own; want=max(0,need-own)
    limit,src=_vgw_vpn_limit(p)
    held={}
    for x in xs:
        if not (depid and dep(x)==depid): held[dep(x)]=held.get(dep(x),0)+1
    by=', '.join(f'{k} ({v})' for k,v in sorted(held.items())[:8])+(' …' if len(held)>8 else '')
    ok=used+want<=limit
    detail=f'{used}/{limit} VPN connections on {vgw} ({src}); this deployment needs {want} more'
    if not ok: detail+=(f'. Held by: {by}. Ask the controller administrator for a reviewed cleanup of old deployments '
                        '(cleanup is disabled in this release); do not delete VPNs to get past it')
    return {'ok':ok,'used':used,'limit':limit,'need':want,'detail':detail}

def _imds(path,timeout=1.0):
    """Read one EC2 instance metadata value (IMDSv2) from the host network; None if unavailable."""
    try:
        tok=requests.put('http://169.254.169.254/latest/api/token',headers={'X-aws-ec2-metadata-token-ttl-seconds':'60'},timeout=timeout).text
        r=requests.get(f'http://169.254.169.254/latest/meta-data/{path}',headers={'X-aws-ec2-metadata-token':tok},timeout=timeout)
        return r.text.strip() if r.status_code==200 else None
    except requests.RequestException:
        return None

def _traffic_path(p,env,c):
    """controller_container traffic leaves from the controller's own network interface. Checks (read-only) that the
    controller sits in the shared subnet whose route tables learn the service routes, and reports the source/destination
    check, which drops spoofed-source (device IP) DNS. Returns (state, detail); never blocks deployment."""
    mode=(c.get('telemetry_integration') or {}).get('dns_source_mode','edns')
    iid=_imds('instance-id'); mac=_imds('mac')
    if not iid: return 'unverified','not running on EC2 (no instance metadata): traffic path not checked'
    subnet=_imds(f'network/interfaces/macs/{mac}/subnet-id') if mac else None
    notes=[]; state='pass'
    if subnet and subnet==env.get('subnet_id'): notes.append(f'controller {iid} is in the shared subnet {subnet}')
    elif subnet: state='unverified'; notes.append(f'controller {iid} is in {subnet}, not the shared subnet {env.get("subnet_id")}; READY still verifies DNS from this controller')
    else: state='unverified'; notes.append(f'controller {iid}: subnet not readable')
    try:
        sdc=p.ec2.describe_instance_attribute(InstanceId=iid,Attribute='sourceDestCheck').get('SourceDestCheck',{}).get('Value')
        if sdc and mode=='spoof':
            state='fail'; notes.append('source/destination check is ON, so device-IP (spoof) DNS is dropped by AWS: use edns or direct, or ask the administrator to turn the check off')
        elif sdc: notes.append(f'source/destination check is ON (fine for {mode} mode; device-IP spoof mode would be dropped)')
        else: notes.append('source/destination check is OFF (device-IP spoof mode can leave the controller)')
    except ClientError as e:
        if state=='pass': state='unverified'
        notes.append(f'source/destination check not readable ({_aws_code(e)}); grant ec2:DescribeInstanceAttribute to check')
    return state,'; '.join(notes)

def doctor(a):
    """Prerequisite checks, one result each: PASS, FAIL or UNVERIFIED (could not be checked). Prints a human report and a
    final 'DOCTOR-JSON {...}' line for the Demo Center. Exit 1 if any check fails."""
    c=cfgload(a.config);validate(c); checks=[]; add=lambda *x,**k: checks.append(_chk(*x,**k))
    svc=c.get('services') or {}
    try:
        csp=CSP(c['infoblox'],'doctor'); csp.get('/api/universalinfra/v1/endpoints')
        add('Infoblox API (NIOS-XaaS endpoints)','pass',f'authenticated at {describe(csp.base)["url"]}')
        if svc.get('threat_defense_enabled',True):
            try: csp.policy(svc.get('security_policy')); add('Threat Defense security policy','pass','policy found')
            except CSPHTTPError as e: add('Threat Defense security policy',*_csp_state(e))
            except RuntimeError as e: add('Threat Defense security policy','fail',str(e))
        else: add('Threat Defense security policy','skipped','Threat Defense is disabled',scope='info')
    except (CSPHTTPError,requests.RequestException) as e: add('Infoblox API (NIOS-XaaS endpoints)',*_csp_state(e))
    except RuntimeError as e: add('Infoblox API (NIOS-XaaS endpoints)','fail',str(e))   # e.g. INFOBLOX_API_KEY not set
    try:
        p=Platform(c['platform'],c['vpn']); ident=p.sts.get_caller_identity()
        add('AWS identity','pass',f"account {ident['Account']} in {p.region}")
    except Exception as e:
        add('AWS identity','fail',f'no usable AWS credentials ({_aws_code(e) or type(e).__name__})'); p=None
    if p:
        env=p.shared(dry=True); missing=[k for k,v in (('VPC',env['vpc_id']),('client subnet',env['subnet_id']),('route table',env['route_table_ids'][0])) if str(v).startswith('<')]
        add('Shared VPC, subnet and route table','fail' if missing else 'pass',
            f"missing: {', '.join(missing)}; the administrator must create the shared network" if missing else f"{env['vpc_id']} · {env['subnet_id']} · {env['route_table_ids'][0]}")
        if not missing:
            vgw=AWS(p,c['vpn'],env).vgw(dry=True)
            add('Shared VGW attached to the VPC','fail' if vgw.startswith('<') else 'pass',
                'no managed VGW attached; the administrator must attach one' if vgw.startswith('<') else vgw)
            if not vgw.startswith('<'):
                room=_vgw_vpn_room(p,vgw,own_active_deployment_id())
                if room is None: add('VPN connections on the shared VGW','unverified','VPN connections not readable (ec2:DescribeVpnConnections)')
                else: add('VPN connections on the shared VGW','pass' if room['ok'] else 'fail',room['detail'])
        pool=ipaddress.ip_network(c['platform']['service_network_pool']['cidr']); prefix=int(c['platform']['service_network_pool'].get('prefix',24))
        used=p.used_service_networks(); free=sum(1 for n in pool.subnets(new_prefix=prefix) if str(n) not in used)
        tused=p.used_tunnel_cidrs(); tfree=sum(1 for t in range(21,255) if f'169.254.{t}.0/30' not in tused)//2
        add('Free service networks and tunnel ranges','pass' if free and tfree else 'fail',
            f'{free} free /{prefix} service network(s), {tfree} free tunnel pair(s) (shared by every realm; not reserved until deploy)')
        r1=_dry_run(p.ec2.create_customer_gateway,BgpAsn=int(c['vpn'].get('customer_gateway_asn',65500)),PublicIp='198.51.100.10',Type='ipsec.1')
        if traffic_execution(c)=='dedicated_client':
            r2=_dry_run(p.ec2.create_security_group,GroupName='infoblox-demo-dry-run',Description='permission check',VpcId=env['vpc_id']) if not missing else ('unverified','skipped: no shared VPC')
            worst='fail' if 'fail' in (r1[0],r2[0]) else 'pass' if (r1[0],r2[0])==('pass','pass') else 'unverified'
            add('EC2 permissions (dry run)',worst,f'CreateCustomerGateway: {r1[1]}; CreateSecurityGroup (demo client): {r2[1]}')
        else:
            add('EC2 permissions (dry run)',r1[0],f'CreateCustomerGateway: {r1[1]} (no demo client EC2 in controller_container mode)')
        add('Traffic path from this controller',*_traffic_path(p,env,c),scope='traffic')
        add('VPN and customer gateway quotas',*_vpn_quotas(p))
    icon={'pass':'✓','fail':'✗','unverified':'?','skipped':'–'}
    for x in checks: print(f"{icon[x['state']]} {x['name']}: {x['detail']}",flush=True)
    failed=[x for x in checks if x['state']=='fail']
    if not failed: print('DOCTOR OK: no prerequisite failed'+(' (some could not be verified)' if any(x['state']=='unverified' for x in checks) else ''),flush=True)
    print('DOCTOR-JSON '+json.dumps({'checks':checks}),flush=True)
    if failed: raise SystemExit(1)

def _load_state(depid):
    if not depid or not spath(depid).exists(): return None
    try: return json.loads(spath(depid).read_text())
    except Exception as e: raise RuntimeError(f'Deployment state for {depid} is unreadable ({e}); refusing to guess. Inspect {spath(depid)}.')

def _select_deployment(a):
    """Return (deployment_id, plan_or_None, is_new).

    Contract (one active deployment per runtime):
      deploy --new [--dry-run]  fresh ID; refused while another deployment is active. A real --new discards
                                any saved plan; a dry run replaces it.
      deploy [--dry-run]        resume the single active deployment; if none is active, execute the saved plan.
      deploy --deployment-id X  only X recorded in this workspace (active or saved plan); cleaned IDs refused.
    A saved plan never overrides an active deployment.
    """
    plan=load_plan(); active=active_states()
    if a.new and a.deployment_id:
        raise RuntimeError('Use either --new or --deployment-id, not both')
    if a.deployment_id:
        st=_load_state(a.deployment_id)
        if st and st.get('phase') in INACTIVE_PHASES:
            raise RuntimeError(f"Deployment {a.deployment_id} is {st.get('phase')} and cannot be resumed. Use deploy --new.")
        if st: return a.deployment_id,(plan if plan and plan['deployment_id']==a.deployment_id else None),False
        if plan and plan['deployment_id']==a.deployment_id: return a.deployment_id,plan,True
        raise RuntimeError(f'Deployment {a.deployment_id} is not recorded in this workspace. No changes made.')
    if a.new:
        if active:
            ids=', '.join(x['deployment_id'] for x in active)
            raise RuntimeError(f'Deployment {ids} is already active in this workspace. Resume it with: demo deploy  (or clean it up first). '
                               'Only one active deployment per runtime is allowed.')
        if plan: print(f"NOTE: {'replacing' if a.dry_run else 'discarding'} saved plan {plan['deployment_id']} because --new was requested.",flush=True)
        return new_id(),None,True
    if len(active)>1:
        raise RuntimeError('Multiple active deployments exist in this workspace: '+', '.join(x['deployment_id'] for x in active)+'. Use --deployment-id to choose one.')
    if len(active)==1:
        depid=active[0]['deployment_id']
        if plan and plan['deployment_id']!=depid:
            print(f"WARNING: ignoring stale saved plan {plan['deployment_id']}; resuming active deployment {depid}. "
                  f"Remove {PLAN.resolve()} once you have confirmed it is not needed.",flush=True)
        return depid,(plan if plan and plan['deployment_id']==depid else None),False
    if plan:
        old=_load_state(plan['deployment_id'])
        if old and old.get('phase') in INACTIVE_PHASES:
            raise RuntimeError(f"Saved plan {plan['deployment_id']} belongs to a deployment that is {old.get('phase')}; it cannot be executed again. "
                               f"Remove {PLAN.resolve()} and plan again with deploy --dry-run --new.")
        return plan['deployment_id'],plan,True
    raise RuntimeError('No resumable deployment found. Use deploy --new (or deploy --dry-run --new) to intentionally create a new deployment.')

def _expires_at(existing_state,c):
    """UTC expiry: kept once recorded, else creation + platform.lifetime_days (default 30). Reported by the host's
    expiry scanner; deletion stays manual while cleanup is disabled."""
    st=existing_state or {}
    if st.get('expires_at'): return st['expires_at']
    days=int((c.get('platform') or {}).get('lifetime_days',30))
    created=st.get('created_at')
    import calendar
    base=calendar.timegm(time.strptime(created,'%Y-%m-%dT%H:%M:%SZ')) if created else time.time()
    return time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(base+days*86400))

def _service_network(cidr):
    hs=list(ipaddress.ip_network(cidr).hosts())
    return {'cidr':str(cidr),'dns':str(hs[2]),'neighbours':[str(hs[3]),str(hs[4])]}

def _checkpoint(depid,phase,base=None,**updates):
    st=dict(base or _load_state(depid) or {})
    st.update(updates); st['deployment_id']=depid; st['phase']=phase
    st['last_updated_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()); save(depid,st); return st

def _lock_for(depid):
    STATE.mkdir(mode=0o700,exist_ok=True)
    fp=(STATE/f'{depid}.lock').open('a+')   # 'a+' so a failed attempt never truncates the holder's PID
    try: fcntl.flock(fp.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        fp.close()
        if depid==RUNTIME_LOCK: raise RuntimeError('ANOTHER DEPLOY/CLEANUP IS RUNNING in this runtime. No changes made.')
        raise RuntimeError(f'DEPLOYMENT ALREADY RUNNING: {depid}. No changes made.')
    fp.seek(0); fp.truncate(); fp.write(str(os.getpid())); fp.flush(); return fp

def _deployment_running(depid):
    lp=STATE/f'{depid}.lock'
    if not lp.exists(): return False,None
    fp=lp.open('r+')
    try:
        fcntl.flock(fp.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(fp.fileno(),fcntl.LOCK_UN); fp.close(); return False,None
    except BlockingIOError:
        try: pid=lp.read_text().strip()
        except Exception: pid='unknown'
        fp.close(); return True,pid

def _phase_index(phase):
    if phase=='bgp-attention': return PHASE_ORDER.index('csp-tunnels-updated')
    return PHASE_ORDER.index(phase) if phase in PHASE_ORDER else -1

def deploy(a):
    c=cfgload(a.config); validate(c)
    runtime_lock=_lock_for(RUNTIME_LOCK)  # noqa: F841 - one deploy/plan/cleanup at a time in this runtime
    depid,plan,is_new=_select_deployment(a)
    existing_state=_load_state(depid)
    # Never act on a deployment or plan created against a different Infoblox portal.
    url=check_state(c['infoblox'],existing_state or plan)
    # The service location is part of the footprint: a recorded deployment or plan keeps the one it was created with.
    loc=c['infoblox']['service_location']; saved_loc=(existing_state or plan or {}).get('service_location')
    loc_changed=False
    if saved_loc and saved_loc!=loc:
        if not (existing_state and demo_locations.untouched(existing_state)) and not (plan and not existing_state):
            raise RuntimeError(f"Service location mismatch: {depid} was created at {saved_loc!r} but config.yaml now says {loc!r}. "
                               'Restore the original service location; no changes were made.')
        # Nothing was created yet (the portal refused the first CREATE, or this is only a plan): take the new location.
        try: demo_locations.check(realm_for_url(url),loc)
        except ValueError as e: raise RuntimeError(str(e)) from None
        print(f'Service location changed from {saved_loc!r} to {loc!r}: {depid} has not created anything yet.',flush=True)
        saved_loc=loc; loc_changed=True
        if plan and plan.get('deployment_id')==depid: plan['service_location']=loc
    if is_new and not saved_loc:
        try: demo_locations.check(realm_for_url(url),loc)
        except ValueError as e: raise RuntimeError(str(e)) from None     # clean CLI error, not a traceback
    mode=traffic_execution(c,existing_state,plan)
    cfg_mode=(c.get('platform') or {}).get('traffic_execution') or 'controller_container'
    if mode!=cfg_mode and (existing_state or plan):
        print(f'NOTE: {depid} was recorded with traffic_execution={mode}; it keeps that mode (config says {cfg_mode}).',flush=True)
    # Lock before touching any shared infrastructure.
    lockfp=_lock_for(depid) if not a.dry_run else None  # noqa: F841 - holds the flock for the whole run
    p=Platform(c['platform'],c['vpn'])
    if not a.dry_run and not os.environ.get('INFOBLOX_DEMO_ADMIN_BOOTSTRAP'):
        probe=p.shared(dry=True)
        missing=[k for k,v in (('VPC',probe['vpc_id']),('client subnet',probe['subnet_id']),('route table',probe['route_table_ids'][0])) if str(v).startswith('<')]
        if missing:
            raise RuntimeError(f"The shared AWS network is missing ({', '.join(missing)}). It is managed by the controller administrator, "
                               'who creates it once with INFOBLOX_DEMO_ADMIN_BOOTSTRAP=1. No changes were made.')
    env=p.shared(dry=a.dry_run)
    existing_svc=(existing_state or {}).get('service_network')
    planned_svc=existing_svc or (plan or {}).get('service_network')
    existing_tunnels=(existing_state or {}).get('tunnel_inside_cidrs')
    planned_tunnels=existing_tunnels or (plan or {}).get('tunnel_inside_cidrs')
    if plan and not existing_state:
        p.revalidate_plan(depid,planned_svc,planned_tunnels)
    alloc=demo_allocator.get()
    if alloc:
        # Host-wide atomic reservation across every runtime and realm (closes the window before CGWs exist in AWS).
        pool=c['platform']['service_network_pool']
        svc_cidr,tunnel_cidrs=alloc.reserve_networks(depid,pool=pool['cidr'],prefix=int(pool.get('prefix',24)),
            tunnel_candidates=[f'169.254.{t}.0/30' for t in range(21,255)],aws_service=p.used_service_networks(),aws_tunnels=p.used_tunnel_cidrs(),
            planned_service=(planned_svc or {}).get('cidr'),planned_tunnels=planned_tunnels,runtime_id=os.environ.get('INFOBLOX_DEMO_RUNTIME_ID'),
            realm=realm_for_url(url),lease=bool(a.dry_run and is_new and not existing_state))
        svc=planned_svc or _service_network(svc_cidr)
    else:
        print('WARNING: no shared reservation registry (/registry) is mounted; networks are checked against AWS and this '
              'runtime only. Recreate the runtime with the current installer or Workspace Manager.',flush=True)
        svc=p.reserve_service(depid,dry=a.dry_run,planned=planned_svc)
        tunnel_cidrs=p.reserve_tunnel_cidrs(depid,planned=planned_tunnels)
    vpn_cfg=dict(c['vpn']); vpn_cfg['tunnel_inside_cidrs']=tunnel_cidrs
    env['service_network']=svc['cidr']
    cc=dict(c['infoblox']); cc.update({'universal_service_name':f'Infoblox-NIOS-XaaS-{safe(depid)}','service_ip':svc['dns'],'service_neighbour_ips':svc['neighbours']}); cs=CSP(cc,depid,new_mode=is_new)
    if not is_new:
        try:
            old_ep,_,_=cs.discover(allow_partial=True)
            if loc_changed and old_ep:
                raise RuntimeError(f"Deployment {depid} already has a NIOS-XaaS endpoint in the portal, so its service location cannot change. "
                                   'Restore the original service location in step 3; no changes were made.')
            if not kpath(depid).exists() and not os.getenv(c['vpn'].get('pre_shared_key_env','IPSEC_PSK')) and not a.dry_run:
                raise RuntimeError('Matching CSP deployment exists but its persisted PSKs are unavailable. Refusing to generate replacements. Restore .demo-secrets for this deployment or provide the known IPSEC_PSK.')
        except Missing:
            if _phase_index((existing_state or {}).get('phase'))>=PHASE_ORDER.index('csp-ready') or (existing_state or {}).get('csp_create_posted_at'):
                raise RuntimeError(f"Deployment {depid} recorded its NIOS-XaaS endpoint {ownership_name(depid)!r} as created, but it is no longer found. "
                                   'Refusing to recreate it automatically; investigate in the Infoblox Portal.')
    if a.dry_run and (is_new or plan):      # a dry run of an existing deployment previews it but never becomes a saved plan
        _atomic_write(PLAN,json.dumps({'deployment_id':depid,'service_network':svc,'tunnel_inside_cidrs':tunnel_cidrs,'region':p.region,'vpc_id':env['vpc_id'],
                                      'portal_url':url,'service_location':loc,'traffic_execution':mode,'created_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())},indent=2))
    # A full shared VGW makes CreateVpnConnection fail after the NIOS-XaaS service exists; check first (read-only).
    vgw0=AWS(p,vpn_cfg,env).vgw(a.dry_run)
    room=None if str(vgw0).startswith('<') else _vgw_vpn_room(p,vgw0,depid)
    if room and not room['ok']:
        if a.dry_run: print('WARNING: shared VGW is full: '+room['detail'],flush=True)
        else: raise RuntimeError('Shared VGW has no room for this deployment\'s VPNs: '+room['detail']+'. This run made no changes.')
    keys=load_psks(depid,c['vpn'],a.dry_run)
    r=describe(url)
    print('Deployment ID:',depid); print('Mode:','NEW' if is_new else 'RECONCILE/RESUME'); print('Infoblox portal:',r['label'],r['url']); print('Shared VPC:',env['vpc_id']); print('Shared subnet:',env['subnet_id']); print('Route table(s):',', '.join(env['route_table_ids'])); print('Allocated service network:',svc['cidr'],'DNS:',svc['dns']); print('Tunnel inside CIDRs:',', '.join(tunnel_cidrs))
    if a.dry_run:
        ep,al,pops,created=cs.ensure(p.region,vpn_cfg,keys,svc,True); aw=AWS(p,vpn_cfg,env); vgw=aw.vgw(True); aw.propagate(vgw,True)
        if mode=='dedicated_client': aw.client(depid,(ep or {}).get('service_ip',svc['dns']),True)
        print('PLAN: NIOS-XaaS + DNS/DHCP/TD + CGWs/VPNs/BGP + '+('dedicated client EC2' if mode=='dedicated_client' else 'traffic from this runtime (no client EC2)')+'; no changes made'); print('PLAN SAVED: deploy it with "Deploy this plan" in the GUI (CLI: demo deploy). It reuses this deployment ID, service network and tunnel CIDRs.'); return
    st=_checkpoint(depid,'planned' if _phase_index((existing_state or {}).get('phase'))<0 else existing_state['phase'],existing_state,
                   portal_url=url,service_location=saved_loc or (loc if is_new else None),region=p.region,vpc_id=env['vpc_id'],subnet_id=env['subnet_id'],route_table_ids=env['route_table_ids'],service_network=svc,tunnel_inside_cidrs=tunnel_cidrs,
                   traffic_execution=mode,
                   created_at=(existing_state or {}).get('created_at') or time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
                   expires_at=_expires_at(existing_state,c))
    # The deployment is now recorded; a saved plan for it (or a stale one discarded by --new) must not be replayed.
    if PLAN.exists() and (is_new or (plan and plan['deployment_id']==depid)): PLAN.unlink()
    with Progress('Provisioning/reconciling NIOS-XaaS service and waiting for service IPs'):
        def on_created(ep0):
            _checkpoint(depid,(_load_state(depid) or st)['phase'],None,csp_create_posted_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
                        csp_endpoint_id=(ep0 or {}).get('id'),csp_endpoint_name=(ep0 or {}).get('name') or ownership_name(depid))
        ep,al,pops,created=cs.ensure(p.region,vpn_cfg,keys,svc,False,on_created=on_created)
    st=_load_state(depid) or st     # keep what on_created recorded
    st=_checkpoint(depid,'csp-ready' if _phase_index(st['phase'])<1 else st['phase'],st,service_ip=ep.get('service_ip'),pop_ips=pops,csp_created=created,
                   csp_endpoint_id=ep.get('id'),csp_universal_service_id=ep.get('universal_service_id'),csp_access_location_id=(al or {}).get('id'),csp_endpoint_name=ep.get('name'))
    aw=AWS(p,vpn_cfg,env); vgw=aw.vgw(False); cg=[]; vp=[]; outs=[]
    for i,ip in enumerate(pops):
        g=aw.cgw(ip,depid,False); cg.append(g); st=_checkpoint(depid,st['phase'],st,vgw_id=vgw,customer_gateway_ids=list(cg))
        v=aw.vpn(g,vgw,tunnel_cidrs[i],keys[i],depid,i+1,False); vp.append(v); st=_checkpoint(depid,st['phase'],st,vpn_connection_ids=list(vp))
        outs.append(aw.outside(v,tunnel_cidrs[i]))
    st=_checkpoint(depid,'aws-vpn-ready' if _phase_index(st['phase'])<2 else st['phase'],st,vgw_id=vgw,customer_gateway_ids=cg,vpn_connection_ids=vp,aws_outside_ips=outs)
    aw.propagate(vgw,False)
    client=aw.client(depid,ep.get('service_ip',svc['dns']),False) if mode=='dedicated_client' else None
    st=_checkpoint(depid,'client-ready' if _phase_index(st['phase'])<3 else st['phase'],st,traffic_execution=mode,**({'client_instance_id':client} if client else {}))
    with Progress('Updating CSP tunnel endpoints with AWS outside IPs'):
        cs.update(ep,al,outs,c['services'],tunnel_cidrs=tunnel_cidrs)
    print('  OK CSP primary and secondary AWS outside tunnel IPs updated.')
    st=_checkpoint(depid,'csp-tunnels-updated',st)
    st=_verify_connectivity(depid,st,aw,vp,outs,vgw,c)
    print('DEMO READY deployment=',depid,('client='+client) if client else 'traffic=this runtime','dns=',st['service_ip'])

def _dns_query_packet(qid,name='infoblox.com'):
    q=b''.join(bytes([len(p)])+p.encode() for p in name.strip('.').split('.'))+b'\x00'
    return struct.pack('!HHHHHH',qid,0x0100,1,0,0,0)+q+struct.pack('!HH',1,1)    # RD, one A/IN question

def service_dns_check(ip,port=53,timeout=60,interval=3,name='infoblox.com'):
    """End-to-end check from this controller: does the NIOS-XaaS service IP answer DNS over the VPN?
    Any well-formed reply with our query ID counts (NOERROR, NXDOMAIN, REFUSED all prove the service answers).
    Returns (ok, detail)."""
    RC={0:'NOERROR',1:'FORMERR',2:'SERVFAIL',3:'NXDOMAIN',4:'NOTIMP',5:'REFUSED'}
    deadline=time.time()+timeout; last='no reply'
    while True:
        qid=secrets.randbelow(65536)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as so:
            so.settimeout(min(interval,max(0.2,deadline-time.time())))
            try:
                so.sendto(_dns_query_packet(qid,name),(ip,port))
                while True:
                    data,src=so.recvfrom(4096)
                    if src[0]==ip and len(data)>=12 and struct.unpack('!H',data[:2])[0]==qid and data[2]&0x80:
                        rc=data[3]&0x0F
                        return True,f'{ip} answered DNS ({RC.get(rc,rc)} for {name} A)'
            except socket.timeout: last=f'no DNS reply from {ip} within {interval}s'
            except OSError as e: last=f'cannot reach {ip}:{port}: {e.strerror or e}'
        if time.time()>=deadline: return False,last
        time.sleep(max(0,min(interval,deadline-time.time())))

def _verify_connectivity(depid,st,aw,vpns,outs,vgw,cfg,dns_check=service_dns_check):
    """Final gate before READY: selected tunnels UP with routes, VPC routes to the service IP via the VGW, and a DNS
    answer from the service IP. Every result is checkpointed; anything short of all three leaves the deployment in the
    resumable attention state (exit 3), never READY."""
    def on_poll(tel): _checkpoint(depid,'csp-tunnels-updated',st,vpn_telemetry=tel)
    with Progress('Waiting for selected IPsec/BGP tunnels to reach UP and learn routes') as prog:
        ok,telemetry=aw.wait_bgp(vpns,outs,timeout=int(cfg['infoblox'].get('provision_timeout_seconds',900)),on_poll=on_poll)
        if not ok: prog.outcome='TIMED OUT'
    now=lambda: time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
    checks={'bgp':{'ok':ok,'detail':'All selected tunnels UP with accepted routes' if ok else 'BGP readiness timeout','observed_at':now()}}
    err=None if ok else 'BGP readiness timeout'
    if ok:
        sip=st.get('service_ip') or (st.get('service_network') or {}).get('dns')
        with Progress('Verifying VPC routes to the NIOS-XaaS service IP') as prog:
            r_ok,r_detail=False,'not checked'
            for _ in range(8):                       # propagated routes can lag the BGP session by a few seconds
                r_ok,r_detail=aw.service_routes(vgw,sip)
                if r_ok: break
                time.sleep(15)
            if not r_ok: prog.outcome='NOT CONFIRMED'
        checks['routes']={'ok':r_ok,'detail':r_detail,'observed_at':now()}
        if not r_ok: err=f'BGP is up but the VPC cannot route to the service IP: {r_detail}'
        else:
            with Progress(f'Checking that {sip} answers DNS from this controller') as prog:
                d_ok,d_detail=dns_check(sip)
                if not d_ok: prog.outcome='NO ANSWER'
            checks['dns']={'ok':d_ok,'detail':d_detail,'observed_at':now()}
            if not d_ok: err=f'BGP and routes are up but the service IP does not answer DNS: {d_detail}'
    if err:
        _checkpoint(depid,'bgp-attention',st,vpn_telemetry=telemetry,service_checks=checks,last_error=err)
        print('\n⚠ CONNECTIVITY ATTENTION REQUIRED:',err, flush=True)
        for i,t in enumerate(telemetry,1): print(f"  Tunnel {i}: outside={t.get('outside_ip')} status={t.get('status')} routes={t.get('routes',0)} {t.get('message') or ''}", flush=True)
        print('Deployment state preserved. Correct connectivity, then resume (GUI: Resume deployment · CLI: demo deploy).', flush=True)
        raise SystemExit(EXIT_ATTENTION)
    for k,v in checks.items(): print(f'  OK {k}: {v["detail"]}', flush=True)
    return _checkpoint(depid,'ready',st,vpn_telemetry=telemetry,service_checks=checks,last_error=None)

def migrate_realm(a):
    """Record the realm of a legacy checkpoint (no portal_url) after verifying it: the deployment's own NIOS-XaaS endpoint
    must be listed by this workspace's portal (read-only GET). A record that never created CSP resources is accepted
    with that as its evidence. Nothing in the cloud is changed."""
    c=cfgload(a.config);validate(c); depid=a.deployment_id; st=_load_state(depid)
    if not st: raise RuntimeError(f'Deployment {depid} is not recorded in this workspace.')
    if st.get('portal_url'): print(f"{depid} already records {st['portal_url']}; nothing to migrate."); return
    url=portal(c['infoblox']); lockfp=_lock_for(RUNTIME_LOCK)  # noqa: F841
    created=st.get('csp_created') or st.get('csp_create_posted_at') or _phase_index(st.get('phase'))>=PHASE_ORDER.index('csp-ready')
    if created:
        ep,complete=CSP(c['infoblox'],depid).owned_endpoint()
        if not ep:
            raise RuntimeError(f"{depid}'s NIOS-XaaS endpoint {ownership_name(depid)!r} is not listed by {url}"
                               +('' if complete else ' (the list could not be proven complete)')
                               +'. It may belong to another realm: open a workspace for that realm and migrate it there. No changes were made.')
        evidence=f"owned endpoint {ep.get('name') or ep.get('id')} listed by {url}"
    else: evidence='no NIOS-XaaS resources were recorded for this deployment'
    _checkpoint(depid,st['phase'],st,portal_url=url,realm_migrated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),realm_migration_evidence=evidence)
    print(f'✓ {depid} recorded as {describe(url)["label"]} ({url}): {evidence}')

def status(a):
    xs=reserved_states()
    if a.deployment_id:xs=[x for x in xs if x.get('deployment_id')==a.deployment_id]
    if not xs: print('No active deployments'); return
    for x in xs:
        dedicated=traffic_execution({'platform':{}},x)=='dedicated_client'
        labels=[('Plan','planned'),('NIOS-XaaS','csp-ready'),('AWS VPN','aws-vpn-ready'),('Route propagation + demo client' if dedicated else 'Route propagation','client-ready'),('Tunnel endpoints','csp-tunnels-updated'),('BGP / routes','ready')]
        phase=x.get('phase','unknown'); running,pid=_deployment_running(x.get('deployment_id'))
        print('Infoblox NIOS-XaaS Demo Status'); print('-'*52)
        print('Deployment :',x.get('deployment_id')); print('Owner      :',os.environ.get('INFOBLOX_DEMO_OWNER','workspace'))
        if x.get('portal_url'): r=describe(x['portal_url']); print('Portal     :',r['label'],r['url'])
        else: print('Portal     : UNKNOWN REALM (legacy record) — verify with: demo migrate-realm --deployment-id',x.get('deployment_id'))
        if x.get('service_location'): print('Location   :',x['service_location'])
        if x.get('expires_at'): print('Expires    :',x['expires_at'],'(cleanup is manual in this release)')
        print('Service IP :',x.get('service_ip') or (x.get('service_network') or {}).get('dns','pending'))
        print('Traffic    :',f"dedicated client EC2 {x.get('client_instance_id') or '(not created yet)'}" if dedicated else 'from this runtime on the controller (no client EC2)')
        print('Process    :',('RUNNING (PID '+str(pid)+')') if running else 'NOT RUNNING / resumable')
        print('Updated    :',x.get('last_updated_at') or 'unknown','(checkpoint, not a live cloud check)')
        if phase=='aws-cleaned':
            print('Result     : ⚠ AWS resources removed; NIOS-XaaS service still present —',x.get('csp_cleanup_detail') or 'remove it in the Infoblox Portal, then run demo cleanup again'); print(); continue
        idx=_phase_index(phase)
        for label,key in labels:
            k=PHASE_ORDER.index(key)
            if phase=='bgp-attention' and key=='ready': mark='⚠'
            elif k<=idx and not (phase=='bgp-attention' and key=='ready'): mark='✓'
            elif running and k==idx+1: mark='⠋'
            else: mark='○'
            print(f'{mark} {label}')
        tel=x.get('vpn_telemetry') or []
        for i,t in enumerate(tel,1): print(f"  Tunnel {i}: outside={t.get('outside_ip')} status={t.get('status')} routes={t.get('routes',0)} {t.get('message') or ''} @ {t.get('observed_at','?')}")
        for k,v in (x.get('service_checks') or {}).items():
            print(f"  Check {k}: {'✓' if v.get('ok') else '✗'} {v.get('detail','')} @ {v.get('observed_at','?')}")
        if phase=='ready': print('Result     : ✓ DEMO READY (as of the last checkpoint)')
        elif phase=='bgp-attention': print('Result     : ⚠ CONNECTIVITY ATTENTION REQUIRED — state preserved; resume with demo deploy')
        else: print('Result     : deployment/reconciliation in progress')
        if x.get('cleanup_errors'): print('Cleanup    : ✗ last cleanup attempt failed:', '; '.join(x['cleanup_errors']))
        if x.get('last_error'): print('Last error :',x.get('last_error'))
        print()

def _aws_code(e): return (getattr(e,'response',None) or {}).get('Error',{}).get('Code','')

def _wait_until(fn,timeout,interval=10):
    deadline=time.time()+timeout
    while True:
        if fn(): return True
        if time.time()>=deadline: return False
        time.sleep(interval)

def cleanup_aws(ec2,st,wait_timeout=900,interval=10):
    """Delete only this deployment's AWS resources, verifying ownership first and absence afterwards.
    Returns a list of error strings (empty = every recorded resource verified gone). Shared VPC/VGW untouched."""
    depid=st['deployment_id']; errors=[]
    def owned(t): return tags(t).get('DeploymentId')==depid and tags(t).get('ManagedBy')==MANAGED
    # VPN connections
    vpns=[]
    for v in st.get('vpn_connection_ids') or []:
        try: x=ec2.describe_vpn_connections(VpnConnectionIds=[v])['VpnConnections'][0]
        except ClientError as e:
            if 'NotFound' in _aws_code(e): continue
            errors.append(f'{v}: describe failed ({_aws_code(e)})'); continue
        if x.get('State')=='deleted': continue
        if not owned(x.get('Tags')): errors.append(f'{v}: not tagged DeploymentId={depid}; left untouched'); continue
        try: ec2.delete_vpn_connection(VpnConnectionId=v); vpns.append(v)
        except ClientError as e: errors.append(f'{v}: delete failed ({_aws_code(e)})')
    def vpns_gone():
        try: return all(x.get('State')=='deleted' for x in ec2.describe_vpn_connections(VpnConnectionIds=vpns)['VpnConnections']) if vpns else True
        except ClientError as e: return 'NotFound' in _aws_code(e)
    if vpns and not _wait_until(vpns_gone,wait_timeout,interval): errors.append('VPN connections did not reach state=deleted in time')
    # Customer gateways (only after their VPNs are gone)
    for g in st.get('customer_gateway_ids') or []:
        try: x=ec2.describe_customer_gateways(CustomerGatewayIds=[g])['CustomerGateways'][0]
        except ClientError as e:
            if 'NotFound' in _aws_code(e): continue
            errors.append(f'{g}: describe failed ({_aws_code(e)})'); continue
        if x.get('State')=='deleted': continue
        if not owned(x.get('Tags')): errors.append(f'{g}: not tagged DeploymentId={depid}; left untouched'); continue
        try: ec2.delete_customer_gateway(CustomerGatewayId=g)
        except ClientError as e: errors.append(f'{g}: delete failed ({_aws_code(e)})')
    # Demo client instance
    iid=st.get('client_instance_id')
    if iid:
        try:
            rs=ec2.describe_instances(InstanceIds=[iid]).get('Reservations',[]); inst=rs[0]['Instances'][0] if rs else None
            if inst and inst.get('State',{}).get('Name')!='terminated':
                if not owned(inst.get('Tags')): errors.append(f'{iid}: not tagged DeploymentId={depid}; left untouched')
                else:
                    ec2.terminate_instances(InstanceIds=[iid])
                    ec2.get_waiter('instance_terminated').wait(InstanceIds=[iid],WaiterConfig={'Delay':15,'MaxAttempts':max(1,wait_timeout//15)})
        except ClientError as e:
            if 'NotFound' not in _aws_code(e): errors.append(f'{iid}: terminate failed ({_aws_code(e)})')
        except Exception as e: errors.append(f'{iid}: did not terminate ({e})')
    # Security groups tagged for this deployment
    try:
        for sg in ec2.describe_security_groups(Filters=[{'Name':'tag:DeploymentId','Values':[depid]},{'Name':'tag:ManagedBy','Values':[MANAGED]}]).get('SecurityGroups',[]):
            try: ec2.delete_security_group(GroupId=sg['GroupId'])
            except ClientError as e: errors.append(f"{sg['GroupId']}: delete failed ({_aws_code(e)})")
    except ClientError as e: errors.append(f'security group lookup failed ({_aws_code(e)})')
    return errors

def cleanup(a):
    c=cfgload(a.config);validate(c)
    xs=[x for x in reserved_states() if not a.deployment_id or x.get('deployment_id')==a.deployment_id]
    if len(xs)!=1:
        raise RuntimeError('Specify --deployment-id. Cleanable deployments: '+(', '.join(x['deployment_id'] for x in xs) or 'none'))
    st=xs[0]; depid=st['deployment_id']
    check_state(c['infoblox'],st)
    if not CLEANUP_ENABLED: raise RuntimeError(f'{CLEANUP_DISABLED_MSG} Deployment: {depid}.')
    runtime_lock=_lock_for(RUNTIME_LOCK); lockfp=_lock_for(depid)
    try: _cleanup_locked(c,st,depid)
    finally: lockfp.close(); runtime_lock.close()

def _cleanup_locked(c,st,depid):
    if st.get('phase')!='aws-cleaned':
        p=Platform(c['platform'],c['vpn'])
        print(f'Cleaning AWS resources owned by {depid} (shared VPC/VGW retained)...',flush=True)
        errors=cleanup_aws(p.ec2,st)
        if errors:
            # Keep phase and PSKs so the cleanup can be retried; never claim success.
            _checkpoint(depid,st['phase'],st,cleanup_errors=errors,cleanup_attempted_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
            for e in errors: print('  ✗',e,flush=True)
            raise RuntimeError('Cleanup incomplete; state and PSKs retained. Fix the errors above and run cleanup again.')
        print('  ✓ AWS VPNs, customer gateways, demo client and security groups verified removed.',flush=True)
        st=_checkpoint(depid,'aws-cleaned',st,cleanup_errors=None,aws_cleaned_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
    # This tool does not delete CSP objects. Only mark the deployment fully cleaned once the owned endpoint is verifiably gone.
    detail=f"NIOS-XaaS endpoint {st.get('csp_endpoint_name') or ownership_name(depid)!r} and its universal service/access location are not deleted by this tool"
    try:
        ep,complete=CSP(c['infoblox'],depid).owned_endpoint(strict=True)   # "verified absent" needs a provably complete list
        if ep: verdict='present'
        elif complete: verdict='absent'
        else: verdict='unverifiable'
    except Exception as e:
        verdict='unverifiable'; detail+=f' (CSP check failed: {e})'
    if verdict=='absent':
        _checkpoint(depid,'cleaned',st,csp_cleanup='verified-absent',cleaned_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        alloc=demo_allocator.get()
        if alloc: alloc.release(depid)      # networks return to the shared pool only after verified removal
        if kpath(depid).exists(): kpath(depid).unlink()
        print(f'✓ Deployment {depid} fully cleaned (CSP endpoint verified absent). Shared VPC/VGW retained.'); return
    _checkpoint(depid,'aws-cleaned',st,csp_cleanup='manual-required' if verdict=='present' else 'unverified',csp_cleanup_detail=detail)
    print(f'⚠ {detail}.')
    print(f'  Remove it in the Infoblox Portal, then select "Verify & finish cleanup" (CLI: demo cleanup --deployment-id {depid}).')
    print('  PSKs and the deployment record are retained until then; its service network stays reserved.')
    raise SystemExit(EXIT_ATTENTION)

def resume(a):
    """Resume this workspace's active deployment, never a saved plan and never a new one. It continues from the last
    checkpoint and reuses everything already created (same as 'deploy' on an active deployment)."""
    active=active_states()
    if a.deployment_id:
        if not any(x.get('deployment_id')==a.deployment_id for x in active):
            st=_load_state(a.deployment_id)
            why=f"is {st.get('phase')}" if st else 'is not recorded in this workspace'
            raise RuntimeError(f'Deployment {a.deployment_id} {why}; there is nothing to resume. No changes made.')
        depid=a.deployment_id
    elif not active:
        raise RuntimeError('No deployment to resume in this workspace. Start one with: demo deploy --new '
                           '(or deploy a saved plan with: demo deploy). No changes made.')
    elif len(active)>1:
        raise RuntimeError('Multiple active deployments exist in this workspace: '+', '.join(x['deployment_id'] for x in active)
                           +'. Choose one with: demo resume --deployment-id <id>. No changes made.')
    else:
        depid=active[0]['deployment_id']
    phase=(_load_state(depid) or {}).get('phase')
    print(f'Resuming deployment {depid} from phase {phase}: existing resources are reused, nothing new is planned.',flush=True)
    a.deployment_id=depid; a.new=False; a.dry_run=False
    return deploy(a)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--config',default='config.yaml');sp=ap.add_subparsers(dest='cmd',required=True)
    x=sp.add_parser('doctor');x.set_defaults(fn=doctor)
    x=sp.add_parser('deploy');x.add_argument('--dry-run',action='store_true');x.add_argument('--deployment-id');x.add_argument('--new',action='store_true',help='intentionally create a new deployment instead of resuming/reconciling');x.set_defaults(fn=deploy)
    x=sp.add_parser('resume',help='resume the active deployment from its last checkpoint');x.add_argument('--deployment-id');x.set_defaults(fn=resume)
    x=sp.add_parser('status');x.add_argument('--deployment-id');x.set_defaults(fn=status)
    x=sp.add_parser('cleanup');x.add_argument('--deployment-id');x.set_defaults(fn=cleanup)
    x=sp.add_parser('migrate-realm',help='verify and record the realm of a legacy deployment record');x.add_argument('--deployment-id',required=True);x.set_defaults(fn=migrate_realm)
    a=ap.parse_args()
    try:
        a.fn(a)
    except KeyboardInterrupt:
        print('\nDeployment interrupted. Checkpointed resources were not deleted.')
        print('Next: demo status, then resume with: demo deploy')
        print('IMPORTANT: do not use --new to resume.')
        raise SystemExit(130)
    except (RuntimeError, ClientError, requests.RequestException) as e:
        print(f'ERROR: {e}', file=sys.stderr, flush=True)
        raise SystemExit(2)
if __name__=='__main__':main()
