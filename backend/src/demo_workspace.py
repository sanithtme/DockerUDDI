from __future__ import annotations
import hashlib, json, os, re, subprocess, time
from pathlib import Path
import requests
from demo_realm import REALMS, LABELS, ENV as REALM_ENV

BASE = Path(os.environ.get('INFOBLOX_DEMO_USERS_ROOT','/var/lib/infoblox-nios-xaas-demo/users'))
REGISTRY = Path(os.environ.get('INFOBLOX_DEMO_REGISTRY','/var/lib/infoblox-nios-xaas-demo/workspaces.json'))
IMAGE = os.environ.get('INFOBLOX_DEMO_IMAGE','infoblox-nios-xaas-demo:2.2.0')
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
    name=sanitize(name); p=BASE/name
    return {'workspace':name,'customer':customer.strip(),'container':f'infoblox-demo-{name}',
            'path':str(p),'port':port_for(name),'mac_prefix':mac_prefix_for(name),'realm':check_realm(realm)}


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
            '-v',f"{r['path']}:/workspace",'-e','PYTHONUNBUFFERED=1',
            '-e','INFOBLOX_DEMO_WORKSPACE=/workspace','-e',f"INFOBLOX_DEMO_OWNER={r['workspace']}",
            '-e',f"INFOBLOX_DEMO_CUSTOMER={r['customer']}",'-e',f"INFOBLOX_DEMO_RUNTIME_ID={r['workspace']}",
            '-e',f"INFOBLOX_DEMO_DHCP_MAC_PREFIX={r['mac_prefix']}",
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
    return out


def job_running(r):
    """True if the workspace backend reports a running job (never recreate a container mid-operation)."""
    try:
        q=requests.get(f"http://127.0.0.1:{r['port']}/api/state",timeout=3)
        return bool(((q.json() or {}).get('job') or {}).get('running'))
    except Exception:
        return False


def _registry_data():
    try: return json.loads(REGISTRY.read_text())
    except Exception: return {}


def save_registry(r):
    REGISTRY.parent.mkdir(parents=True,exist_ok=True)
    data=_registry_data(); data[r['workspace']]=r
    REGISTRY.write_text(json.dumps(data,indent=2)+'\n'); os.chmod(REGISTRY,0o600)


def registered(name):
    """The saved registry entry for a workspace, or None if it was never installed by this portal."""
    return _registry_data().get(sanitize(name))


def get_record(name):
    name=sanitize(name); data=_registry_data()
    return data.get(name) or record(name)


def container_status(r):
    x=subprocess.run(['docker','inspect','-f','{{.State.Status}}',r['container']],text=True,capture_output=True)
    return (x.stdout.strip() if x.returncode==0 else 'not-created') or 'unknown'


def wait_health(r, timeout=45):
    url=f"http://127.0.0.1:{r['port']}/api/health"; end=time.time()+timeout; last=''
    while time.time()<end:
        try:
            q=requests.get(url,timeout=2)
            if q.ok: return q.json()
            last=f'HTTP {q.status_code}'
        except requests.RequestException as e: last=str(e)
        time.sleep(1)
    raise RuntimeError(f'Workspace container started but web health did not become ready: {last}')


def create(name,customer='', build_if_missing=True, realm=None):
    r=record(name,customer,resolve_realm(sanitize(name),realm,registered(name))); ensure_dirs(r)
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
        elif customer and old.get('customer') != customer:
            subprocess.run(['docker','rm','-f',r['container']],check=True,stdout=subprocess.DEVNULL)
            subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)
        else:
            subprocess.run(['docker','start',r['container']],check=False,stdout=subprocess.DEVNULL)
            r['customer']=old.get('customer') or customer
    else:
        subprocess.run(docker_args(r),check=True,stdout=subprocess.DEVNULL)
    save_registry(r); health=wait_health(r); r['health']=health; r['status']='running'; return r


def stop(name):
    r=get_record(name); subprocess.run(['docker','stop',r['container']],check=True,stdout=subprocess.DEVNULL); return r


def start(name):
    r=get_record(name); subprocess.run(['docker','start',r['container']],check=True,stdout=subprocess.DEVNULL); wait_health(r); return r


def list_records():
    data=_registry_data(); out=[]
    for name,r in sorted(data.items()):
        x=dict(r); x['status']=container_status(x); out.append(x)
    return out
