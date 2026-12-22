from __future__ import annotations
import copy, ipaddress, json, os, re, shutil, signal, socket, subprocess, sys, threading, time, uuid, requests
import yaml
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from demo_identity import identity, secure_workspace, secure_file
from demo_realm import REALMS, LABELS, portal, check_runtime, pinned_realm, realm_for_url, describe
import demo_locations
import web_guard
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).resolve().parents[3] / "config" / "unified.example.yaml"
WORKSPACE = Path(os.environ.get("INFOBLOX_DEMO_WORKSPACE", str(Path.home()/".infoblox-demo"))).expanduser().resolve()
STATIC = Path(__file__).resolve().parent / "static"
JOBS = WORKSPACE / "web-jobs"
LOG_TAIL_LINES = 400
_lock = threading.Lock()
_current = None
_session_api_key = None
_readiness = None

INACTIVE_PHASES={"cleaned","aws-cleaned"}  # mirrors demo_tool.INACTIVE_PHASES
AWS_FREE_PHASES={"planned","csp-ready"}     # checkpoint phases before any AWS resource is created
EXIT_ATTENTION=3                            # mirrors demo_tool.EXIT_ATTENTION
CLEANUP_ENABLED=False                       # mirrors demo_tool.CLEANUP_ENABLED (cleanup blocked in this release)
CLEANUP_DISABLED=("Cleanup is disabled in this release until the CSP deletion contract and AWS ownership checks are validated. "
                  "The deployment record and PSKs are preserved; ask the controller administrator for a reviewed cleanup.")
REALM_CHOICES=[{"realm":k,"label":LABELS[k],"url":v} for k,v in REALMS.items()]
RUNTIME_ID=os.environ.get("INFOBLOX_DEMO_RUNTIME_ID","")
# Set by the Workspace Manager for its containers: then only it (which holds the token) may call this API.
RUNTIME_TOKEN=os.environ.get("INFOBLOX_DEMO_RUNTIME_TOKEN","")

def _portal_view(cfg=None):
    """Portal the workspace uses: {'realm','label','url','pinned','error'}."""
    cfg=_config() if cfg is None else cfg
    try: pinned=pinned_realm()
    except RuntimeError as e: return {"realm":None,"label":"Invalid","url":None,"pinned":None,"error":str(e)}
    try:
        # Before "demo setup" writes config.yaml, a pinned runtime is already bound to its realm.
        view=describe(REALMS[pinned] if pinned and not cfg.get("infoblox") else check_runtime(cfg.get("infoblox") or {})); view["error"]=None
    except RuntimeError as e: view={"realm":None,"label":"Invalid","url":None,"error":str(e)}
    view["pinned"]=pinned
    return view

def _account():
    """Infoblox account recorded when the API key was validated (name and ID only)."""
    import demo_account
    return demo_account.load(WORKSPACE)

def _states():
    d=WORKSPACE/"deployment"/"deployment-state"
    states=[]
    if d.exists():
        for p in d.glob("*.json"):
            try:
                x=json.loads(p.read_text()); x["_mtime"]=p.stat().st_mtime; states.append(x)
            except Exception: pass
    states.sort(key=lambda x:x.get("_mtime",0), reverse=True)
    return states

def _active_state():
    xs=[x for x in _states() if x.get("phase") not in INACTIVE_PHASES]
    return xs[0] if xs else None

def _cleanup_pending_state():
    """Most recent deployment whose AWS side is cleaned but whose CSP service is not verified gone."""
    xs=[x for x in _states() if x.get("phase")=="aws-cleaned"]
    if not xs: return None
    x=xs[0]
    return {k:x.get(k) for k in ("deployment_id","phase","csp_cleanup","csp_cleanup_detail","csp_endpoint_name","aws_cleaned_at","service_network","last_updated_at")}

def _pending_plan():
    p=WORKSPACE/"deployment"/".pending-plan.json"
    try: x=json.loads(p.read_text())
    except Exception: return None
    return {k:x.get(k) for k in ("deployment_id","service_network","tunnel_inside_cidrs","region","portal_url","created_at")} if x.get("deployment_id") else None

_STAGE_MARKS={"✓":"ok","⚠":"warn","✗":"failed","SKIPPED":"skipped"}
_STAGE_HEAD=re.compile(r"^== (\d+)\. (.+)$")
_STAGE_DONE=re.compile(r"^   (✓|⚠|✗|SKIPPED) ?(.*)$")

def traffic_stages(lines,running):
    """Stages of a `demo traffic` run from its own output: the runner prints '== N. name' when a stage starts
    and '   <mark> detail' as the stage's last line. A stage with no mark is running, or interrupted if the job ended."""
    out=[]
    for line in lines:
        m=_STAGE_HEAD.match(line)
        if m:
            out.append({"n":int(m.group(1)),"name":m.group(2).strip(),"status":"run","detail":""}); continue
        d=_STAGE_DONE.match(line)
        if d and out:
            out[-1]["status"]=_STAGE_MARKS[d.group(1)]; out[-1]["detail"]=d.group(2).strip()[:300]
    if not running:
        for st in out:
            if st["status"]=="run": st["status"]="interrupted"
    return out

def _job_dict(job):
    if not job: return None
    p=job.get("proc")
    running=p is not None and p.poll() is None
    log=Path(job["log"])
    lines=[]
    if log.exists(): lines=log.read_text(errors="replace").splitlines()
    tail=lines[-LOG_TAIL_LINES:]
    if running: job["ended"]=None
    elif not job.get("ended"): job["ended"]=time.time()
    elapsed=int((job.get("ended") or time.time())-job["started"])
    out={"id":job["id"],"action":job["action"],"label":job.get("label") or job["action"],"kind":job.get("kind") or job["action"],"running":running,"returncode":None if running else (p.poll() if p else job.get("returncode")),"started":job["started"],"elapsed":elapsed,"log_tail":tail}
    if job["action"]=="traffic": out["stages"]=traffic_stages(lines,running)
    return out

def _env():
    env=os.environ.copy(); env["INFOBLOX_DEMO_WORKSPACE"]=str(WORKSPACE); env["INFOBLOX_DEMO_OWNER"]=identity(); env["PYTHONUNBUFFERED"]="1"
    if _session_api_key: env["INFOBLOX_API_KEY"]=_session_api_key
    return env

def _config():
    p=WORKSPACE/"config.yaml"
    if not p.exists(): return {}
    try: return yaml.safe_load(p.read_text()) or {}
    except Exception: return {}

STATE_OK={"pass":True,"fail":False,"unverified":None,"skipped":None}

def _check(name, scope, state, detail, action=""):
    """One readiness result. state: pass | fail | unverified (could not be checked) | skipped (not applicable).
    'ok' is kept for older clients: True, False, or None for unverified/skipped."""
    if state in (True,False,None): state={True:"pass",False:"fail",None:"unverified"}[state]
    return {"name":name,"scope":scope,"state":state,"ok":STATE_OK[state],"detail":detail,"action":action}

def _probe(method, base, path, key, *, json_body=None, params=None, timeout=12, required=True, scheme="Token"):
    """(state, detail, http_status) for one CSP API. 2xx proves API access only, never a licence. 401 is a rejected key.
    403 is access denied (role, tenant scope or entitlement; the API cannot tell which): FAIL when the API is required
    for the requested operation, otherwise UNVERIFIED. 404, 5xx and network errors cannot be judged: UNVERIFIED."""
    url=base.rstrip("/")+path
    headers={"Authorization":f"{scheme} {key}","Accept":"application/json","Content-Type":"application/json"}
    try:
        r=requests.request(method,url,headers=headers,json=json_body,params=params,timeout=timeout,allow_redirects=False)
    except requests.exceptions.SSLError: return "fail","TLS certificate verification failed",None
    except requests.RequestException as e: return "unverified",f"not reachable: {type(e).__name__}",None
    c=r.status_code
    if 300<=c<400: return "fail",f"HTTP {c}: redirect refused (the API key is never sent to another host)",c
    if c==401: return "fail","HTTP 401: API key rejected",c
    if c==403: return ("fail" if required else "unverified"),"HTTP 403: access denied (the key's role or tenant entitlement does not allow this API; not proof of a missing licence)",c
    if c==404: return "unverified","HTTP 404: API not available at this portal",c
    if c>=500: return "unverified",f"HTTP {c}: service unavailable, retry later",c
    if not r.ok: return "unverified",f"HTTP {c}: unexpected response",c
    return "pass",f"API access confirmed (HTTP {c})",c

def _portal_transport(base):
    """Separate DNS and HTTPS/TLS results for the portal host, without sending the API key."""
    host=urlparse(base).hostname
    try:
        addrs=sorted({a[4][0] for a in socket.getaddrinfo(host,443,proto=socket.IPPROTO_TCP)})
        dns=("pass",f"{host} resolves to {', '.join(addrs[:3])}")
    except OSError as e:
        return [("Portal DNS resolution","fail",f"{host} does not resolve ({e})"),("Portal HTTPS and TLS","unverified","not checked: DNS failed")]
    try:
        r=requests.get(base.rstrip("/")+"/",timeout=8,allow_redirects=False)
        tls=("pass",f"TLS certificate verified; HTTPS answered (HTTP {r.status_code})")
    except requests.exceptions.SSLError: tls=("fail","TLS certificate verification failed")
    except requests.RequestException as e: tls=("fail",f"HTTPS connection failed: {type(e).__name__}")
    return [("Portal DNS resolution",)+dns,("Portal HTTPS and TLS",)+tls]

def _controller_capacity():
    """Disk and memory of this controller as seen from the runtime (mandatory minimums), plus load as information."""
    out=[]
    try:
        free=shutil.disk_usage(WORKSPACE).free
        out.append(("Controller disk","pass" if free>=512*2**20 else "fail",f"{free/2**30:.1f} GiB free for the workspace (minimum 0.5 GiB)"))
    except OSError as e: out.append(("Controller disk","unverified",f"not readable: {e}"))
    try:
        mem={l.split(":")[0]:int(l.split()[1]) for l in open("/proc/meminfo") if ":" in l}
        avail=mem.get("MemAvailable",0)*1024
        out.append(("Controller memory","pass" if avail>=256*2**20 else "fail",f"{avail/2**30:.1f} GiB available (minimum 0.25 GiB)"))
    except (OSError,ValueError): out.append(("Controller memory","unverified","/proc/meminfo not readable"))
    return out

def _live_tunnels(st, vpns):
    """Live AWS view of each selected tunnel, matched by the recorded outside IP (same rule as the engine)."""
    outs=st.get("aws_outside_ips") or []; byid={v.get("VpnConnectionId"):v for v in vpns}
    if not outs: return None
    tunnels=[]
    for vid,ip in zip(st.get("vpn_connection_ids") or [],outs):
        m=[t for t in (byid.get(vid) or {}).get("VgwTelemetry") or [] if t.get("OutsideIpAddress")==ip]
        t=m[0] if len(m)==1 else {}
        tunnels.append({"vpn":vid,"outside_ip":ip,"status":t.get("Status") or "UNKNOWN","routes":int(t.get("AcceptedRouteCount",0) or 0),
                        "message":t.get("StatusMessage") or ("" if m else "selected tunnel not reported by AWS")})
    return {"tunnels":tunnels,"bgp_ready":bool(tunnels) and all(t["status"]=="UP" and t["routes"]>=1 for t in tunnels),
            "observed_at":time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}

def _reconcile_state(st, cfg, key):
    if not st: return {"state":"none","verified":True,"detail":"No local active deployment record"}
    depid=st.get("deployment_id"); live=None
    # Verify the AWS resources recorded in the checkpoint without modifying them.
    aws_ok=False; aws_detail="No AWS resource IDs recorded"
    try:
        import boto3
        ec2=boto3.client("ec2",region_name=st.get("region") or cfg.get("platform",{}).get("region"))
        ids=st.get("vpn_connection_ids") or []
        if ids:
            got=[v for v in ec2.describe_vpn_connections(VpnConnectionIds=ids).get("VpnConnections",[]) if v.get("State")!="deleted"]
            aws_ok=len(got)==len(ids); aws_detail=f"{len(got)}/{len(ids)} recorded VPN connections found"
            live=_live_tunnels(st,got)
        elif st.get("client_instance_id"):
            got=ec2.describe_instances(InstanceIds=[st["client_instance_id"]]).get("Reservations",[])
            aws_ok=bool(got); aws_detail="Recorded client instance found" if got else "Recorded client instance not found"
        elif st.get("customer_gateway_ids"):
            # Stopped after the customer gateways, before the VPNs (e.g. VpnConnectionLimitExceeded).
            cg=st["customer_gateway_ids"]
            got=[g for g in ec2.describe_customer_gateways(CustomerGatewayIds=cg).get("CustomerGateways",[]) if g.get("State")!="deleted"]
            aws_ok=len(got)==len(cg); aws_detail=f"{len(got)}/{len(cg)} recorded customer gateways found (no VPNs yet)"
        elif st.get("phase") in AWS_FREE_PHASES:
            # Stopped before the AWS step: no AWS resources are expected yet, so there is nothing to mismatch.
            aws_ok=True; aws_detail=f"No AWS resources created yet (stopped at {st.get('phase')})"
    except Exception as e:
        aws_detail=f"AWS reconciliation failed: {e}"
    # Verify that the CSP endpoint belongs to this deployment.
    inf=cfg.get("infoblox",{})
    csp_ok=False; csp_detail="Not verified"
    try:
        if not st.get("portal_url"):
            raise RuntimeError(f"UNKNOWN REALM: this record predates realm metadata; verify it with demo migrate-realm --deployment-id {depid}")
        saved=st["portal_url"].rstrip("/"); base=portal(inf)
        if saved!=base: raise RuntimeError(f"deployment was created against {saved} but this workspace now uses {base}")
        hdr={"Authorization":f"{inf.get('auth_scheme','Token')} {key}","Accept":"application/json"}
        get=lambda p: requests.get(base+p,headers=hdr,timeout=12,allow_redirects=False)
        def items(body):
            raw=(body or {}).get("results") if isinstance((body or {}).get("results"),list) else (body or {}).get("result")
            return raw if isinstance(raw,list) else ([raw] if isinstance(raw,dict) and raw else [])
        name=''.join(c if c.isalnum() or c in '._-' else '-' for c in depid)[:48]
        expected=f"Infoblox-Sales-{name}-Endpoint"; site=f"Infoblox-Sales-{name}-SITE"
        def owned(ep):
            tagsets=[ep.get("tags") or {}, (ep.get("universal_service") or {}).get("tags") or {}]
            return ep.get("name")==expected or any(str(t.get("deployment-id") or t.get("DeploymentId") or "")==depid for t in tagsets)
        r=get("/api/universalinfra/v1/endpoints")
        if r.ok:
            ambiguous=False
            csp_ok=any(owned(e) for e in items(r.json()) if isinstance(e,dict))
            csp_detail="Owned CSP endpoint found"
            if not csp_ok:
                # Same fallback as the deploy engine: the endpoint list can leave an existing endpoint out (observed
                # live). Read it by ID through this deployment's own access location (exact site name).
                a=get("/api/universalinfra/v1/accesslocations")
                ids={str(x.get("endpoint_id")).rstrip("/").split("/")[-1] for x in (items(a.json()) if a.ok else [])
                     if isinstance(x,dict) and x.get("name")==site and x.get("endpoint_id")}
                if len(ids)==1:
                    e=get("/api/universalinfra/v1/endpoints/"+ids.pop())
                    ep=(e.json() or {}) if e.ok else {}
                    ep=ep.get("result") if isinstance(ep.get("result"),dict) else ep
                    csp_ok=isinstance(ep,dict) and owned(ep)
                    csp_detail="Owned CSP endpoint found through its access location"
                elif len(ids)>1: ambiguous=True; csp_detail=f"Access location {site} points at {len(ids)} endpoints (ambiguous)"
            if not csp_ok and not ambiguous:
                if st.get("phase")=="planned" and not (st.get("csp_create_posted_at") or st.get("csp_created")):
                    # Nothing was created. The engine refuses a new deployment while this record is active, so it must
                    # be resumable; resume looks for an owned endpoint before it creates one, so it never duplicates.
                    csp_ok=True; csp_detail="No NIOS-XaaS service created yet; resume retries the create"
                else: csp_detail="Owned CSP endpoint not found (absent, or not listed by the API)"
        else: csp_detail=f"CSP verification HTTP {r.status_code}"
    except (requests.RequestException, RuntimeError) as e:
        csp_detail=f"CSP verification failed: {e}"
    # "verified" means the reconciliation completed. Only state "verified" means the deployment itself was confirmed.
    base={"deployment_id":depid,"live":live}
    if aws_ok and csp_ok: return {**base,"state":"verified","verified":True,"detail":f"{aws_detail}; {csp_detail}"}
    if not aws_ok and not csp_ok: return {**base,"state":"stale","verified":True,"detail":f"{aws_detail}; {csp_detail}"}
    return {**base,"state":"partial","verified":True,"detail":f"{aws_detail}; {csp_detail}"}

def _expiry_view(st):
    """Expiry of the local deployment, plus what the host's expiry scanner last reported (/registry)."""
    if not st: return None
    import demo_expiry
    status,exp=demo_expiry.classify(st,time.time(),_lifetime_days())
    host=None
    try:
        rep=json.loads(Path("/registry/expiry-report.json").read_text())
        host=next((r for r in rep.get("deployments",[]) if r.get("deployment_id")==st.get("deployment_id")),None)
        if host: host={"status":host.get("status"),"generated_at":rep.get("generated_at")}
    except (OSError,ValueError): pass
    return {"status":status,"expires_at":time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(exp)) if exp else None,
            "hours_left":round((exp-time.time())/3600,1) if exp else None,"host_report":host,
            "extended_at":st.get("extended_at"),"extension_days":_extension_days(),
            "extendable":bool(exp) and _extension_days()>0 and not st.get("extended_at") and st.get("phase") not in INACTIVE_PHASES}

def _platform():
    return (_config() or {}).get("platform") or {}

def _lifetime_days():
    import demo_expiry
    return int(_platform().get("lifetime_days") or demo_expiry.DEFAULT_LIFETIME_DAYS)

def _extension_days():
    import demo_expiry
    v=_platform().get("extension_days")
    return demo_expiry.EXTENSION_DAYS if v is None else int(v)   # 0 = no extension

def extend_expiry(now=None):
    """Extend the active deployment's lifetime once by platform.extension_days (default 20), from its current expiry
    (or from now if it already passed). Refused while a job runs, and under the engine's deployment lock, so a deploy
    or resume never overwrites it; the engine keeps a recorded expires_at. Returns the new expiry view."""
    import demo_expiry, fcntl
    now=time.time() if now is None else now
    st=_active_state()
    if not st: raise ValueError("No active deployment to extend")
    if _extension_days()<=0: raise ValueError("Extending deployments is switched off by the administrator")
    if st.get("extended_at"): raise ValueError(f"This deployment was already extended on {st['extended_at']}; it can be extended once")
    if _current and _current.get("proc") and _current["proc"].poll() is None: raise RuntimeError("Another operation is running; extend once it ends")
    depid=st["deployment_id"]; d=WORKSPACE/"deployment"/"deployment-state"; path=d/f"{depid}.json"
    with (d/f"{depid}.lock").open("a+") as lk:
        try: fcntl.flock(lk.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError("The deployment is locked by another operation; try again shortly")
        cur=json.loads(path.read_text())
        if cur.get("extended_at"): raise ValueError("This deployment was already extended; it can be extended once")
        exp=demo_expiry.expiry_of(cur,_lifetime_days())
        if not exp: raise ValueError("This deployment has no recorded creation or expiry time")
        days=_extension_days(); iso=lambda t: time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(t))
        cur.update(expires_at=iso(max(exp,now)+days*86400),extended_at=iso(now),extended_by_days=days,
                   expires_at_before_extension=iso(exp))
        tmp=path.with_name(path.name+".tmp"); tmp.write_text(json.dumps(cur,indent=2)); os.chmod(tmp,0o600); os.replace(tmp,path)
    return _expiry_view(_active_state())

def _status_view(local, authed):
    """What the GUI may show about the local deployment, and whether READY is confirmed.

    READY is confirmed only when the checkpoint says ready AND either this session's own deploy job just wrote it
    (the engine verified BGP, routes and DNS) or the last live reconciliation found both the AWS and the CSP side and,
    where tunnels are recorded, every selected tunnel UP with routes. A partial reconciliation is never READY."""
    rec=(_readiness or {}).get("reconciliation") or {"state":"unverified","verified":False,"detail":"Credential/readiness required"}
    if local and rec.get("deployment_id") not in (None,local.get("deployment_id")):
        rec={"state":"unverified","verified":False,"detail":"The last live check was for a different deployment record"}
    fresh=bool(local and _current and _current.get("action") in {"deploy","cleanup"} and local.get("_mtime",0)>=_current["started"]-1)
    visible=local if authed and ((rec.get("verified") and rec.get("state") in {"verified","partial"}) or fresh) else None
    live=rec.get("live")
    ready_verified=bool(local and local.get("phase")=="ready" and authed and
                        (fresh or (rec.get("state")=="verified" and (live or {}).get("bgp_ready") is not False)))
    source="job" if fresh else "live" if rec.get("state") in {"verified","partial"} else "checkpoint"
    return {"visible":visible,"reconciliation":rec,"ready_verified":ready_verified,"status_source":source,
            "verified_at":(_readiness or {}).get("checked_at") if source=="live" else None,"live":live if source=="live" else None}

def _doctor_checks(cp_out, returncode):
    """Engine prerequisite results from the 'DOCTOR-JSON' line; one failing card if the engine gave none."""
    for line in reversed(cp_out.splitlines()):
        if line.startswith("DOCTOR-JSON "):
            try: return [x for x in json.loads(line[12:]).get("checks",[]) if not x.get("name","").startswith("Infoblox API")]
            except ValueError: break
    tail=cp_out.strip()[-500:] or "no output"
    return [{"name":"AWS deployment access","state":"pass" if returncode==0 else "fail","detail":tail,"scope":"deployment"}]

def run_readiness():
    global _readiness
    checks=[]; cfg=_config(); key=_session_api_key or os.environ.get("INFOBLOX_API_KEY"); svc=(cfg or {}).get("services") or {}
    add=lambda *a,**k: checks.append(_check(*a,**k))
    def done(dep_ok=False,traffic_verified=False,rec=None):
        global _readiness
        _readiness={"checked_at":time.time(),"deployment_ready":dep_ok,"traffic_ready":dep_ok and traffic_verified,"traffic_verified":traffic_verified,
                    "checks":checks,"reconciliation":rec or {"state":"unverified","verified":False,"detail":"Credential required"}}
        return _readiness
    try:
        secure_workspace(create=True); add("Controller workspace","deployment","pass",f"Isolated workspace for {identity()}")
    except Exception as e:
        add("Controller workspace","deployment","fail",str(e),"Use SSM Run As / a unique Linux user and correct workspace ownership")
    for name,state,detail in _controller_capacity(): add(name,"deployment",state,detail,"Free disk or memory on the controller, or ask the administrator")
    if not key:
        add("Infoblox authentication","deployment","fail","API credential missing","Enter the API key for this web session")
        return done()
    pv=_portal_view(cfg); base=pv["url"]
    if pv["error"]:
        add("Infoblox portal","deployment","fail",pv["error"],"Fix the realm in step 3 (or restore the workspace's original portal setting)")
        return done(rec={"state":"unverified","verified":False,"detail":"Portal configuration invalid"})
    add("Infoblox portal","deployment","pass",f"{pv['label']} · {base}"+(" (pinned by installer)" if pv["pinned"] else ""))
    for name,state,detail in _portal_transport(base): add(name,"deployment",state,detail,"Check the controller's DNS, proxy and outbound HTTPS access")
    scheme=(cfg.get("infoblox") or {}).get("auth_scheme","Token")
    st,detail,code=_probe("GET",base,"/api/universalinfra/v1/endpoints",key,scheme=scheme)
    auth_ok=st=="pass" or code==403
    add("Infoblox authentication","deployment","pass" if auth_ok else st,"Authenticated" if auth_ok else detail,"Verify the API key belongs to this realm's tenant")
    if auth_ok:
        add("NIOS-XaaS API access","deployment",st,detail,"The key needs access to Universal Infrastructure (NIOS-XaaS)")
        add("Licences and entitlements","deployment","unverified",
            "Not verifiable: no verified licensing API is used. API access is shown separately; a missing NIOS-XaaS entitlement surfaces as an error when the service is created.")
        probes=[("DNS API access","dns_enabled","GET","/api/ddi/v1/dns/view",None,{"_limit":1}),
                ("DHCP / IPAM API access","dhcp_enabled","GET","/api/ddi/v1/ipam/ip_space",None,{"_limit":1}),
                ("Asset Insights API access",None,"POST","/api/v1/assets/search",{"page_size":1,"sync":{"mode":"FULL"}},None),
                ("TIDE API access",None,"GET","/tide/api/data/threats/state",None,{"type":"host","rlimit":1,"data_format":"json"})]
        for name,flag,method,path,body,params in probes:
            if flag and not svc.get(flag,True):
                add(name,"info","skipped",f"{name.split(' API')[0]} is disabled in step 3"); continue
            pst,pdetail,_=_probe(method,base,path,key,json_body=body,params=params,required=False,scheme=scheme)
            add(name,"traffic",pst,pdetail,"Needed for demo traffic; ask the tenant administrator for access")
    else:
        add("NIOS-XaaS API access","deployment","unverified","Not checked because authentication failed")
    try:
        import traffic_helpers
        h_ok,h_detail=traffic_helpers.check()
    except Exception as e:
        h_ok,h_detail=False,f"helper check failed: {e}"
    add("Traffic helpers","traffic","pass" if h_ok else "fail","Available: "+h_detail if h_ok else h_detail,
        "Rebuild the demo image and recreate the runtime with --cap-add NET_RAW --cap-add NET_BIND_SERVICE")
    # AWS and Threat Defense prerequisites come from the engine's doctor, one card each (read-only, EC2 dry runs only).
    try:
        cp=subprocess.run([sys.executable,"-c","import sys; from demo_launcher import main; sys.exit(main())","readiness"],cwd=str(WORKSPACE),env=_env(),capture_output=True,text=True,timeout=90)
        for x in _doctor_checks(cp.stdout+"\n"+cp.stderr,cp.returncode):
            add(x["name"],x.get("scope","deployment"),x["state"],x["detail"],"Ask the controller administrator" if x["name"].startswith(("Shared","EC2","VPN","AWS","Free")) else "")
    except subprocess.TimeoutExpired:
        add("AWS deployment access","deployment","unverified","AWS prerequisite checks timed out")
    # Only a FAIL blocks deployment; UNVERIFIED is shown but does not block.
    dep_ok=auth_ok and not any(c["state"]=="fail" for c in checks if c["scope"]=="deployment")
    traffic_verified=all(c["state"] in ("pass","skipped") for c in checks if c["scope"]=="traffic")
    rec=_reconcile_state(_active_state(),cfg,key) if auth_ok else None
    return done(dep_ok,traffic_verified,rec)

# Checks that only matter when a deployment has to create new VPNs or reserve new networks. An existing deployment
# being resumed already holds them, so these never block Resume. The engine still re-checks the VGW room itself.
RESUME_NOT_REQUIRED={"VPN connections on the shared VGW","Free service networks and tunnel ranges","VPN and customer gateway quotas"}

def resume_blockers(gate):
    """Failed deployment checks that also block resuming an existing deployment."""
    return [c for c in (gate or {}).get("checks",[]) if c.get("scope")=="deployment" and c.get("state")=="fail"
            and c.get("name") not in RESUME_NOT_REQUIRED]

def start_job(action, args=None, *, label=None, kind=None):
    global _current
    args=args or []
    with _lock:
        if _current and _current.get("proc") and _current["proc"].poll() is None:
            raise RuntimeError("Another demo operation is already running")
        JOBS.mkdir(parents=True,exist_ok=True)
        jid=str(uuid.uuid4())[:8]; log=JOBS/f"{jid}.log"
        cmd=[sys.executable,"-c","import sys; from demo_launcher import main; sys.exit(main())",action,*args]
        env=_env()
        f=log.open("w",buffering=1)
        p=subprocess.Popen(cmd,cwd=str(WORKSPACE),env=env,stdout=f,stderr=subprocess.STDOUT,text=True,start_new_session=True)
        _current={"id":jid,"action":action,"label":label or action,"kind":kind or action,"proc":p,"started":time.time(),"log":str(log),"file":f}
        return _job_dict(_current)

# ---------------------------------------------------------------- deployment parameters (config.yaml)
# Only these non-secret keys are exposed to / accepted from the browser. "locked" keys define the
# deployment footprint and cannot change while a non-cleaned deployment exists in this workspace.
AWS_REGION_RE=re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")
CONFIG_FIELDS={
    # Realm selects the canonical portal URL (infoblox.base_url is derived from it, never typed).
    "infoblox.realm":{"type":"choice","choices":list(REALMS),"locked":True},
    "infoblox.service_location":{"type":"str","locked":True,"max":80},
    "infoblox.endpoint_size":{"type":"choice","choices":["S","M","L"],"locked":True},
    "infoblox.provision_timeout_seconds":{"type":"int","min":300,"max":3600},
    "infoblox.poll_interval_seconds":{"type":"int","min":5,"max":120},
    "platform.aws_region":{"admin":True,"type":"region","locked":True},
    "platform.lifetime_days":{"admin":True,"type":"int","min":1,"max":60,"optional":True},
    "platform.extension_days":{"admin":True,"type":"int","min":0,"max":60,"optional":True},
    "platform.traffic_execution":{"admin":True,"type":"choice","choices":["controller_container","dedicated_client"],"optional":True},
    "platform.client_instance_type":{"admin":True,"type":"str","locked":True,"pattern":r"^[a-z0-9]+\.[a-z0-9]+$"},
    "platform.shared_vpc.cidr":{"admin":True,"type":"cidr","locked":True},
    "platform.shared_vpc.client_subnet_cidr":{"admin":True,"type":"cidr","locked":True},
    "platform.service_network_pool.cidr":{"admin":True,"type":"cidr","locked":True},
    "platform.service_network_pool.prefix":{"admin":True,"type":"int","min":16,"max":28,"locked":True},
    "vpn.customer_gateway_asn":{"admin":True,"type":"int","min":1,"max":4294967294,"locked":True},
    "vpn.aws_bgp_asn":{"admin":True,"type":"int","min":1,"max":4294967294,"locked":True},
    "services.dns_enabled":{"type":"bool"},
    "services.dhcp_enabled":{"type":"bool"},
    "services.threat_defense_enabled":{"type":"bool"},
    "services.security_policy":{"type":"str","max":120},
    "telemetry_integration.dns_source_mode":{"type":"choice","choices":["spoof","edns","direct","bind"]},
    "telemetry_integration.tide_limit":{"type":"int","min":1,"max":1000},
    "telemetry_integration.max_assets":{"type":"int","min":0,"max":5000},
    "telemetry_integration.dhcp.subnet":{"admin":True,"type":"ip"},
    "telemetry_integration.dhcp.cidr":{"admin":True,"type":"int","min":8,"max":30},
    "telemetry_integration.dhcp.range_start":{"admin":True,"type":"ip"},
    "telemetry_integration.dhcp.range_end":{"admin":True,"type":"ip"},
    "telemetry_integration.dhcp.lease_hours":{"admin":True,"type":"int","min":0,"max":168,"optional":True},
    # The DHCP scope is derived from the relay (the controller) per deployment, in the deployment's own IP space
    # (named after the deployment ID); the values here apply only when the administrator sets a scope that contains it.
    "telemetry_integration.dhcp.relay_agent_ip":{"admin":True,"type":"ip","optional":True},
    # SE-editable (step 2): extra demo zones (each prefixed with the deployment's short ID) and extra DHCP ranges inside
    # the deployment's scope. Shown and accepted as comma-separated text, stored as lists (demo_scope.py).
    "telemetry_integration.zones.extra":{"type":"zones","optional":True},
    "telemetry_integration.dhcp.extra_ranges":{"type":"ranges","optional":True},
}
EXTRA_KEYS=("telemetry_integration.zones.extra","telemetry_integration.dhcp.extra_ranges")

def _dig(d, dotted):
    for k in dotted.split("."):
        if not isinstance(d, dict) or k not in d: return None
        d=d[k]
    return d

def _put(d, dotted, value):
    ks=dotted.split(".")
    for k in ks[:-1]:
        if not isinstance(d.get(k), dict): d[k]={}
        d=d[k]
    if value is None: d.pop(ks[-1], None)
    else: d[ks[-1]]=value

def _template():
    try: return yaml.safe_load(TEMPLATE.read_text()) or {}
    except Exception: return {}

def _coerce(key, spec, raw):
    t=spec["type"]
    if t in ("zones","ranges"):
        import demo_scope
        try: v=demo_scope.parse_zone_names(raw) if t=="zones" else demo_scope.parse_ranges(raw)
        except ValueError as e: raise ValueError(f"{key}: {e}")
        return v or None
    if raw is None or (isinstance(raw,str) and not raw.strip()):
        if spec.get("optional"): return None
        raise ValueError(f"{key} is required")
    if t=="bool":
        if isinstance(raw,bool): return raw
        raise ValueError(f"{key} must be true or false")
    if t=="int":
        try: v=int(raw)
        except (TypeError,ValueError): raise ValueError(f"{key} must be a whole number")
        if not spec.get("min",v)<=v<=spec.get("max",v): raise ValueError(f"{key} must be between {spec['min']} and {spec['max']}")
        return v
    v=str(raw).strip()
    if t=="choice":
        if v not in spec["choices"]: raise ValueError(f"{key} must be one of {', '.join(spec['choices'])}")
        return v
    if t=="region":
        if not AWS_REGION_RE.match(v): raise ValueError(f"{key} must be an AWS region such as eu-north-1")
        return v
    if t=="url":
        u=urlparse(v)
        if u.scheme!="https" or not (u.hostname or "").endswith(".infoblox.com"): raise ValueError(f"{key} must be an https://*.infoblox.com portal URL")
        return f"https://{u.hostname}"
    if t=="ip":
        try: return str(ipaddress.IPv4Address(v))
        except ValueError: raise ValueError(f"{key} must be an IPv4 address")
    if t=="cidr":
        try: return str(ipaddress.IPv4Network(v,strict=True))
        except ValueError: raise ValueError(f"{key} must be an IPv4 network such as 10.10.0.0/16")
    if len(v)>spec.get("max",200): raise ValueError(f"{key} is too long")
    if spec.get("pattern") and not re.match(spec["pattern"],v): raise ValueError(f"{key} has an invalid format")
    return v

def _realm_of(cfg):
    inf=cfg.get("infoblox") or {}
    return inf.get("realm") or realm_for_url(inf.get("base_url") or REALMS["us"])

_request=threading.local()   # per-request facts set by the handler (ThreadingHTTPServer: one thread per request)

def _admin_edit():
    """Administrator view and administrator-managed parameters. On for the whole container with
    INFOBLOX_DEMO_ADMIN_EDIT=1, or for one request the Workspace Manager marks as an administrator's (SSO admin list or
    administrator code). That mark is trusted only on a request that also carries this container's runtime token."""
    return os.environ.get("INFOBLOX_DEMO_ADMIN_EDIT")=="1" or bool(getattr(_request,"admin",False))

def _footprint_state():
    """Newest deployment that still owns cloud resources (anything not fully cleaned): footprint stays locked."""
    xs=[x for x in _states() if x.get("phase")!="cleaned"]
    return xs[0] if xs else None

def get_config_view():
    p=WORKSPACE/"config.yaml"; exists=p.exists(); cfg=_config() if exists else _template()
    active=_footprint_state(); pv=_portal_view(cfg)
    if not exists and pv.get("pinned"):                                       # what setup will write
        inf=cfg.setdefault("infoblox",{}); inf["realm"]=pv["pinned"]
        inf["service_location"]=demo_locations.default(pv["pinned"],inf.get("service_location"))
    values={k:_dig(cfg,k) for k in CONFIG_FIELDS}; values["infoblox.realm"]=_realm_of(cfg)
    import demo_scope
    values["telemetry_integration.zones.extra"]=", ".join(values.get("telemetry_integration.zones.extra") or [])
    values["telemetry_integration.dhcp.extra_ranges"]=demo_scope.range_text(values.get("telemetry_integration.dhcp.extra_ranges"))
    values["platform.traffic_execution"]=values.get("platform.traffic_execution") or "controller_container"
    locs=demo_locations.choices(pv.get("pinned") or values["infoblox.realm"])
    return {"exists":exists,"values":values,"locations":locs,"location_validated":bool(locs),"admin_edit":_admin_edit(),
            "fields":{k:{x:y for x,y in s.items()} for k,s in CONFIG_FIELDS.items()},
            "realms":REALM_CHOICES,"portal":pv,
            "realm_pinned":pv.get("pinned"),
            "locked":bool(active),"locked_reason":(f"Deployment {active.get('deployment_id')} is active. Footprint parameters are locked until it is cleaned up." if active else ""),
            # A deployment that never created anything may still change its service location (e.g. after a CREATE refused with 400).
            "location_open":bool(active) and demo_locations.untouched(active),
            "dhcp_scope":_scope_view(cfg)}

def _scope_view(cfg):
    """The DHCP scope this runtime would use (relay = configured address, else this runtime's own IP), so step 2 can
    say where extra ranges must sit. Same derivation as the engine (demo_scope.dhcp_scope)."""
    import demo_scope
    d=((cfg or {}).get("telemetry_integration") or {}).get("dhcp") or {}
    try:
        relay=d.get("relay_agent_ip") or demo_scope.local_ipv4()
        sc=demo_scope.dhcp_scope(d,relay,((cfg.get("platform") or {}).get("shared_vpc") or {}).get("client_subnet_cidr"))
        return {**sc,"relay":relay}
    except (ValueError,TypeError): return None

def save_config(values):
    if not isinstance(values,dict): raise ValueError("values must be an object")
    p=WORKSPACE/"config.yaml"
    cfg=_config() if p.exists() else _template()
    if not cfg: raise ValueError("No configuration template available")
    original=copy.deepcopy(cfg); active=_footprint_state(); errors=[]
    pinned=pinned_realm()
    realm=values.get("infoblox.realm") or pinned or _realm_of(original)
    if not p.exists() and pinned:                                             # fresh config: same as demo setup
        inf=cfg.setdefault("infoblox",{}); inf.update(realm=pinned,base_url=REALMS[pinned])
        inf["service_location"]=demo_locations.default(pinned,inf.get("service_location"))
        (cfg.get("telemetry_integration") or {}).pop("tenant_url",None)
    for key,raw in values.items():
        spec=CONFIG_FIELDS.get(key)
        if not spec: errors.append(f"{key} is not an editable parameter"); continue
        try: v=_coerce(key,spec,raw)
        except ValueError as e: errors.append(str(e)); continue
        current=_realm_of(original) if key=="infoblox.realm" else _dig(original,key)
        if key=="infoblox.realm" and pinned and v!=pinned:
            errors.append(f"infoblox.realm is fixed to {LABELS[pinned]} for this workspace (chosen at install time)"); continue
        if spec.get("admin") and v!=current and not _admin_edit():
            errors.append(f"{key} is managed by the controller administrator and cannot be changed here"); continue
        if key=="infoblox.service_location" and (v!=current or not active):   # an existing deployment keeps its location
            try: v=demo_locations.check(realm,v)
            except ValueError as e: errors.append(str(e)); continue
        if key=="infoblox.service_location" and active and v!=current and demo_locations.untouched(active):
            _put(cfg,key,v); continue
        if spec.get("locked") and active and v!=current:
            errors.append(f"{key} is locked while deployment {active.get('deployment_id')} is active"); continue
        if key=="infoblox.realm":
            # One canonical portal for provisioning and telemetry; drop any legacy per-feature URL.
            _put(cfg,"infoblox.realm",v); _put(cfg,"infoblox.base_url",REALMS[v]); _put(cfg,"telemetry_integration.tenant_url",None); continue
        _put(cfg,key,v)
    d=(cfg.get("telemetry_integration") or {}).get("dhcp") or {}
    if d.get("subnet") and d.get("cidr"):
        try:
            net=ipaddress.IPv4Network(f"{d['subnet']}/{d['cidr']}",strict=True)
            for k in ("range_start","range_end"):
                if d.get(k) and ipaddress.IPv4Address(d[k]) not in net: errors.append(f"DHCP {k.replace('_',' ')} {d[k]} is outside {net}")
            if d.get("range_start") and d.get("range_end") and ipaddress.IPv4Address(d["range_start"])>ipaddress.IPv4Address(d["range_end"]):
                errors.append("DHCP range start must not be after range end")
        except ValueError: errors.append("DHCP subnet/cidr is not a valid network boundary")
    extra=_dig(cfg,"telemetry_integration.dhcp.extra_ranges")
    if extra and "telemetry_integration.dhcp.extra_ranges" in values:
        import demo_scope
        sc=_scope_view(cfg)
        if sc: errors+=demo_scope.fit_ranges(sc,sc["relay"],extra)[1]
    if errors: raise ValueError("; ".join(errors))
    secure_workspace(create=True)
    changed_extra=any(_dig(original,k)!=_dig(cfg,k) for k in EXTRA_KEYS)
    p.write_text(yaml.safe_dump(cfg,sort_keys=False),encoding="utf-8"); secure_file(p)
    view=get_config_view()
    if changed_extra: view["applied"]=_apply_extra()
    return view

def _apply_extra():
    """After step 2 changed the extra zones or ranges of a DEMO READY deployment: regenerate telemetry.config.yaml and
    start the mapping job, which creates what is missing and checks it (nothing is deleted: a removed zone or range
    stays in the Infoblox Portal until cleanup). Before READY, the deploy maps them itself."""
    st=_active_state()
    if not st or st.get("phase")!="ready": return {"state":"later","detail":"Created by the deploy, after DEMO READY."}
    if not (_session_api_key or os.environ.get("INFOBLOX_API_KEY")): return {"state":"pending","detail":"Saved. Validate the API key, then use Check mapping in step 4."}
    try:
        # `demo telemetry -- map` regenerates telemetry.config.yaml from config.yaml first, then maps (same as Check mapping).
        job=start_job("telemetry",["--","map"],label="Map DNS zone and DHCP scope to this NIOS-XaaS",kind="service")
        return {"state":"mapping","detail":"Saved. Creating the new zones and ranges now (step 4 shows the result).","job":job.get("id")}
    except RuntimeError as e: return {"state":"pending","detail":f"Saved. {e}; use Check mapping in step 4 once it ends."}

# ---------------------------------------------------------------- post-deployment operations
# high-volume-dns is not offered: the generated config leaves it disabled for safety (it would be refused).
TD_SCENARIOS={"normal-dns","blocked-domain","suspicious-domain","mixed-workload"}
QTYPES={"A","AAAA","PTR","TXT","CNAME","MX","SRV","NS","SOA","CAA"}
DOMAIN_RE=re.compile(r"^(?=.{1,253}$)([A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\.?$")

def _num(body,key,lo,hi,cast=float):
    v=body.get(key)
    if v in (None,""): return None
    try: v=cast(v)
    except (TypeError,ValueError): raise ValueError(f"{key} must be a number")
    if not lo<=v<=hi: raise ValueError(f"{key} must be between {lo} and {hi}")
    return v

def _traffic_args(body):
    out=["--all"]
    for key,flag,lo,hi,cast in (("limit","--limit",1,500,int),("duration","--duration",1,900,float),("rate","--rate",0.1,20,float)):
        v=_num(body,key,lo,hi,cast)
        if v is not None: out+=[flag,str(v)]
    if body.get("dry_run"): out.append("--dry-run")
    return out

def _source_mode(body):
    sm=body.get("source_mode")
    if sm in (None,""): return []
    if sm not in SOURCE_MODES: raise ValueError("source_mode must be spoof, edns, direct or bind")
    return ["--source-mode",sm]

def telemetry_plan(action, body):
    """Translate a validated browser request into (label, kind, demo-telemetry argv)."""
    if action=="prepare": return "Prepare Asset Insights inventory + TIDE domains","service",["prepare"]
    if action=="map": return "Map DNS zone and DHCP scope to this NIOS-XaaS","service",["map"]
    if action=="discover": return "Discover devices (Asset Insights)","service",["discover"]
    if action=="tide": return "Fetch TIDE threat domains","service",["td","fetch"]
    if action=="zones":
        op=body.get("operation","apply")
        if op not in {"apply","verify","status","test"}: raise ValueError("zones operation must be apply, verify, status or test")
        if op=="test":
            limit=_num(body,"limit",1,50,int) or 5
            return "DNS zones · internal-domain queries","traffic",["zones","test","--limit",str(limit),*_source_mode(body)]+(["--dry-run"] if body.get("dry_run") else [])
        return f"DNS zones · {op}","service",["zones",op]
    if action=="ipam":
        op=body.get("operation","apply")
        if op not in {"apply","status","leases"}: raise ValueError("ipam operation must be apply, status or leases")
        if op=="leases": return "DHCP leases · read back from the portal","service",["ipam","leases","--limit","200","--show","50"]
        return f"DHCP network (IPAM) · {op}","service",["ipam",op]
    if action=="dnsquery":
        aid=str(body.get("asset_id") or "")
        if not aid or not _known_asset(aid): raise ValueError("asset_id must be a device from the discovered inventory")
        name=str(body.get("name") or "").strip()
        if name!="auto" and not DOMAIN_RE.match(name): raise ValueError("name must be a valid DNS name (or 'auto' for a PTR of the device IP)")
        qt=str(body.get("qtype") or "A").upper()
        if qt not in QTYPES: raise ValueError("unsupported query type")
        count=_num(body,"count",1,10,int) or 1
        args=["dns","query","--asset",aid,"--name",name,"--type",qt,"--count",str(count),*_source_mode(body)]
        if body.get("dry_run"): args.append("--dry-run")
        return f"Test query · {qt} {name}","traffic",args
    if action=="dns":
        profile=body.get("profile","normal")
        if profile not in {"normal","security-demo"}: raise ValueError("profile must be normal or security-demo")
        args=["dns","run","--profile",profile]
        qt=[str(q).upper() for q in (body.get("query_types") or [])]
        if qt:
            bad=[q for q in qt if q not in QTYPES]
            if bad: raise ValueError(f"unsupported query types: {', '.join(bad)}")
            args+=["--query-types",",".join(qt)]
        doms=[str(x).strip() for x in (body.get("domains") or []) if str(x).strip()]
        if doms:
            bad=[x for x in doms if not DOMAIN_RE.match(x)]
            if bad or len(doms)>50: raise ValueError("domains must be up to 50 valid DNS names")
            args+=["--domains",",".join(doms)]
        return "DNS queries","traffic",args+_traffic_args(body)+_source_mode(body)
    if action=="td":
        sc=body.get("scenario")
        if sc not in TD_SCENARIOS: raise ValueError("unknown Threat Defense scenario")
        return f"Threat Defense · {sc}","traffic",["td","run","--scenario",sc]+_traffic_args(body)+_source_mode(body)
    if action=="dhcp":
        count=_num(body,"count",1,200,int) or 5
        op=body.get("operation","request")
        if op not in {"discover","request"}: raise ValueError("operation must be discover or request")
        args=["dhcp","synthetic","--count",str(count),"--operation",op]
        mp=os.environ.get("INFOBLOX_DEMO_DHCP_MAC_PREFIX","")
        if re.fullmatch(r"[0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2}",mp): args+=["--mac-prefix",mp]
        if body.get("dry_run"): args.append("--dry-run")
        return f"DHCP · {count} synthetic clients ({op})","traffic",args
    raise ValueError("unsupported action")

TELEMETRY_ACTIONS={"prepare","map","discover","tide","zones","ipam","dns","dnsquery","td","dhcp"}

# ---------------------------------------------------------------- traffic launch (shared by the API and the schedule)
def traffic_gate():
    """None when traffic and service jobs may run now, else (http_status, payload)."""
    st=_active_state()
    if not st or st.get("phase")!="ready":
        return 409,{"error":"Services and traffic need a DEMO READY deployment. Finish provisioning first."}
    if not (_session_api_key or os.environ.get("INFOBLOX_API_KEY")):
        return 412,{"error":"Enter and validate the Infoblox API key first"}
    if not _status_view(st,True)["ready_verified"]:
        return 409,{"error":"The deployment is recorded as ready but not confirmed live. Run the access check (step 2) "
                          "or resume the deployment, then try again.","reconciliation":_status_view(st,True)["reconciliation"]}
    return None

def launch_traffic(action, body):
    """Start a traffic or service job. ValueError = bad request, RuntimeError = another job is running."""
    body=body or {}
    if action in TELEMETRY_ACTIONS:
        label,kind,targs=telemetry_plan(action,body)
        return start_job("telemetry",["--",*targs],label=label,kind=kind)
    if action=="traffic":
        args=(["--dry-run"] if body.get("dry_run") else [])+(["--skip-dhcp"] if body.get("skip_dhcp") else [])
        return start_job("traffic",args,label="Full customer demo"+(" (dry run)" if body.get("dry_run") else ""),kind="traffic")
    raise ValueError("unsupported action")

# ---------------------------------------------------------------- repeating traffic (one schedule per workspace)
# The SE picks how often a run repeats and for how long. The schedule lives in this container, so it keeps running
# with the browser closed. It never outlives the deployment's expiry, runs only while the deployment is confirmed
# READY and the API key is held (a restarted container waits for the key), and never overlaps another job.
# Default: once a deployment is confirmed READY and the key is held, the full demo repeats every hour until the
# deployment expires (telemetry_integration.schedule_every_minutes, 0 = no default). The default is applied once per
# deployment: after the SE sets or stops a schedule, it is never re-created for that deployment.
SCHEDULE_ACTIONS={"traffic":"Full demo","dns":"DNS queries","td":"Threat Defense","dhcp":"DHCP"}
SCHEDULE_EVERY_MIN=(60,480,720,1440)      # every 1, 8, 12 or 24 hours
UNTIL_EXPIRY=0                            # hours=0: until the deployment expires (follows an extension)
SCHEDULE_HOURS=(24,72,168,UNTIL_EXPIRY,240)   # 240 = the older "until expiry" value, treated as UNTIL_EXPIRY
DEFAULT_SCHEDULE_EVERY=60
_schedule=None
_sched_lock=threading.RLock()

def _schedule_file(): return WORKSPACE/"state"/"schedule.json"
def _schedule_marker(): return WORKSPACE/"state"/"schedule-default.json"

def _default_every():
    """Minutes between default full-demo runs (config telemetry_integration.schedule_every_minutes), 0 = off."""
    v=((_config() or {}).get("telemetry_integration") or {}).get("schedule_every_minutes",DEFAULT_SCHEDULE_EVERY)
    try: v=int(v)
    except (TypeError,ValueError): return DEFAULT_SCHEDULE_EVERY
    return v if v==0 or v in SCHEDULE_EVERY_MIN else DEFAULT_SCHEDULE_EVERY

def _default_handled(dep_id):
    try: return json.loads(_schedule_marker().read_text()).get("deployment_id")==dep_id
    except (OSError,ValueError,AttributeError): return False

def _mark_default_handled(dep_id, how):
    p=_schedule_marker(); p.parent.mkdir(parents=True,exist_ok=True); tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"deployment_id":dep_id,"how":how,"at":time.time()})+"\n"); os.chmod(tmp,0o600); os.replace(tmp,p)

def _until(st, hrs, now):
    import demo_expiry
    exp=demo_expiry.expiry_of(st,_lifetime_days())
    if hrs in (UNTIL_EXPIRY,240): return exp or now+240*3600
    return min(now+hrs*3600,exp) if exp else now+hrs*3600

def _save_schedule():
    p=_schedule_file()
    if _schedule is None:
        try: p.unlink()
        except FileNotFoundError: pass
        return
    p.parent.mkdir(parents=True,exist_ok=True); tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps(_schedule)+"\n"); os.chmod(tmp,0o600); os.replace(tmp,p)

def _load_schedule():
    global _schedule
    try:
        d=json.loads(_schedule_file().read_text())
        _schedule=d if isinstance(d,dict) and d.get("action") in SCHEDULE_ACTIONS and d.get("until") and d.get("next_at") else None
    except (OSError,ValueError): _schedule=None

def schedule_view(now=None):
    s=_schedule
    if not s: return None
    now=now or time.time()
    v={k:s.get(k) for k in ("action","body","every_minutes","hours","created_at","until","next_at","runs","last","waiting","deployment_id","auto")}
    v.update(label=SCHEDULE_ACTIONS[s["action"]],next_in=max(0,int(s["next_at"]-now)))
    return v

def set_schedule(action, body, every_minutes, hours, now=None, auto=False):
    global _schedule
    if action not in SCHEDULE_ACTIONS: raise ValueError(f"action must be one of: {', '.join(SCHEDULE_ACTIONS)}")
    try: every=int(every_minutes); hrs=int(hours)
    except (TypeError,ValueError): raise ValueError("every_minutes and hours must be numbers")
    if every not in SCHEDULE_EVERY_MIN: raise ValueError(f"every_minutes must be one of {SCHEDULE_EVERY_MIN}")
    if hrs not in SCHEDULE_HOURS: raise ValueError(f"hours must be one of {SCHEDULE_HOURS}")
    body={k:v for k,v in (body or {}).items() if k!="dry_run"}   # scheduled runs are real runs
    if action!="traffic": telemetry_plan(action,body)              # refuse a bad request now, not at the first run
    st=_active_state()
    if not st or st.get("phase")!="ready": raise ValueError("A schedule needs a DEMO READY deployment")
    now=now or time.time(); until=_until(st,hrs,now)
    if until<=now: raise ValueError("The deployment has expired")
    with _sched_lock:
        _schedule={"action":action,"body":body,"every_minutes":every,"hours":hrs,"created_at":now,"until":until,
                   "next_at":now,"runs":0,"last":None,"waiting":None,"deployment_id":st.get("deployment_id"),"auto":bool(auto)}
        _save_schedule(); _mark_default_handled(st.get("deployment_id"),"default" if auto else "set")
    return schedule_view(now)

def stop_schedule():
    global _schedule
    with _sched_lock:
        dep=(_schedule or {}).get("deployment_id") or (_active_state() or {}).get("deployment_id")
        _schedule=None; _save_schedule()
        if dep: _mark_default_handled(dep,"stopped")   # a stopped default is not re-created for this deployment

def _apply_default_schedule(now, gate):
    """Create the default hourly full demo for a confirmed READY deployment that never had one. Returns True if created."""
    every=_default_every()
    st=_active_state()
    if not every or not st or st.get("phase")!="ready" or _default_handled(st.get("deployment_id")): return False
    if gate(): return False                      # not confirmed live, or no API key yet: try again on the next tick
    try: set_schedule("traffic",{},every,UNTIL_EXPIRY,now=now,auto=True)
    except ValueError: _mark_default_handled(st.get("deployment_id"),"refused"); return False
    return True

def schedule_tick(now=None, launch=None, gate=None):
    """Start the scheduled run when it is due. Returns what happened: none, ended, waiting, blocked, busy, invalid, started."""
    global _schedule
    with _sched_lock:
        now=now or time.time()
        if not _schedule and not _apply_default_schedule(now,gate or traffic_gate): return "none"
        s=_schedule
        st=_active_state()
        if st and s.get("hours") in (UNTIL_EXPIRY,240) and st.get("deployment_id")==s.get("deployment_id"):
            s["until"]=_until(st,s["hours"],now)   # follows an extension of the deployment
        if now>=s["until"] or not st or st.get("deployment_id")!=s.get("deployment_id"):
            _schedule=None; _save_schedule(); return "ended"
        if now<s["next_at"]: return "waiting"
        g=(gate or traffic_gate)()
        if g:
            s["waiting"]=g[1].get("error"); _save_schedule(); return "blocked"
        try: job=(launch or launch_traffic)(s["action"],s["body"])
        except RuntimeError:
            s["waiting"]="Another operation is running; this run starts when it ends"; _save_schedule(); return "busy"
        except ValueError:
            _schedule=None; _save_schedule(); return "invalid"
        s.update(runs=s["runs"]+1,last={"at":now,"job":(job or {}).get("id")},waiting=None,next_at=now+s["every_minutes"]*60)
        _save_schedule(); return "started"

def _schedule_loop():
    while True:
        time.sleep(20)
        try: schedule_tick()
        except Exception: pass   # never let the timer thread die

SOURCE_MODES={"spoof","edns","direct","bind"}

def _load_json(p):
    try: return json.loads(Path(p).read_text())
    except Exception: return None

def _telemetry_cfg():
    """The generated telemetry config (written when the deployment became ready), or {}."""
    try: return yaml.safe_load((WORKSPACE/"telemetry.config.yaml").read_text()) or {}
    except Exception: return {}

def _iso_mtime(p):
    try: return time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(Path(p).stat().st_mtime))
    except OSError: return None

def _discovery_view(limit=300):
    """Asset Insights inventory summary from the local asset store (same rules as `demo assets summary`)."""
    from collections import Counter
    path=WORKSPACE/"state"/"assets.json"
    if not path.exists(): return None
    try:
        from asset_store import JSONAssetStore
        assets=JSONAssetStore(path).list()
    except Exception as e:
        return {"error":f"asset store unreadable: {e}"}
    real=[a for a in assets if "demo-synthetic" not in (a.tags or [])]
    by_source=Counter()
    for a in real:
        for src in (a.discovery_source or "unknown").split(","): by_source[src.strip() or "unknown"]+=1
    by_type=Counter((a.device_type or "unknown") for a in real)
    ips={ip for a in real for ip in (a.ips or ([a.ip] if a.ip else []))}
    devices=sorted(real,key=lambda a:((a.hostname or a.asset_id).lower()))
    return {"updated_at":_iso_mtime(path),"assets":len(real),"synthetic":len(assets)-len(real),"distinct_ips":len(ips),
            "with_ip":sum(1 for a in real if a.dns_eligible),"with_mac":sum(1 for a in real if a.dhcp_eligible),
            "by_source":by_source.most_common(10),"by_type":by_type.most_common(10),"truncated":len(devices)>limit,
            "devices":[{"asset_id":a.asset_id,"hostname":a.hostname,"ip":a.ip,"ips":len(a.ips or []),"mac":a.mac,"type":a.device_type,
                        "vendor":a.vendor,"os":a.os,"source":a.discovery_source,"last_seen":a.last_seen,
                        "dns":a.dns_eligible,"dhcp":a.dhcp_eligible} for a in devices[:limit]]}

def _tide_view():
    from collections import Counter
    t=_load_json(WORKSPACE/"state"/"tide_domains.json")
    if not t: return None
    doms=t.get("domains") or []
    # The TIDE class (from the note "TIDE <class>/<property>") is what an SE recognises; the category is the scenario set
    # (blocked or suspicious) that decides which Threat Defense scenarios have domains to query.
    cls=lambda d: (d.get("note") or "").split(" ",1)[1].split("/")[0] if (d.get("note") or "").startswith("TIDE ") else (d.get("category") or "unknown")
    sets=Counter((d.get("category") or "blocked") for d in doms)
    return {"fetched_at":t.get("fetched_at"),"count":len(doms),
            "by_category":Counter(cls(d) for d in doms).most_common(8),
            "scenario_sets":{"blocked":sets.get("blocked",0)+sets.get("default",0),"suspicious":sets.get("suspicious",0)+sets.get("default",0)},
            "sample":[{"name":d.get("name"),"category":cls(d)} for d in doms[:15]]}

def _runs_view(limit=40):
    """Most recent DNS / Threat Defense run summaries and DHCP client results from the run ledger."""
    from demo_core.ledger import RunLedger
    out=[]
    for e in reversed(RunLedger(WORKSPACE/"state"/"run_ledger.jsonl").read_all()[-limit:]):
        if e.get("kind")=="dhcp":
            out.append({k:e.get(k) for k in ("kind","asset_id","operation","ok","mac","ip","message","dry_run","timestamp","dora","outcome","lease_check","run")})
        elif e.get("kind") in ("dns","threat-defense"):
            out.append({k:e.get(k) for k in ("kind","label","started","finished","total","answered","failed","rcodes","by_qtype",
                                               "source_mode","planned_qps","achieved_qps","duration_s","dry_run","dns_server")}
                       |{"devices":len(e.get("assets") or []),"notes":(e.get("notes") or [])[:3],
                         "errors":sorted((e.get("errors") or {}).items(),key=lambda kv:-kv[1])[:3]})
    return out

def _traffic_view():
    """How traffic will be sent: identity mode, helper status, DHCP path. No secrets."""
    tc=_telemetry_cfg(); cfg=_config()
    dns=tc.get("dns") or {}; dhcp=tc.get("dhcp") or {}; ipam=tc.get("ipam") or {}
    helper=next((c for c in ((_readiness or {}).get("checks") or []) if c.get("name")=="Traffic helpers"),None)
    from generators.dhcp import default_mac_prefix
    mp=default_mac_prefix()                                   # same rule the DHCP commands use
    import shutil as _sh
    return {"dns_source_mode":dns.get("source_mode") or (cfg.get("telemetry_integration") or {}).get("dns_source_mode") or "edns",
            "dns_server":dns.get("server"),"telemetry_config":bool(tc),
            "helpers":{"dnssend":bool(_sh.which("ibdemo-dnssend")),"dras":bool(_sh.which("dras")),
                       "checked":helper is not None,"ok":(helper or {}).get("ok"),"detail":(helper or {}).get("detail")},
            "dhcp":{"server":dhcp.get("server"),"provider":("dras" if _sh.which("dras") else "built-in") if dhcp.get("provider","auto") in ("auto","dra") else dhcp.get("provider"),
                    "relay":(dhcp.get("dra") or {}).get("relay_agent_ip"),"ip_space":ipam.get("ip_space"),"mac_prefix":mp,
                    "subnets":[f"{s.get('address')}/{s.get('cidr')}" for s in (ipam.get("subnets") or [])],
                    "ranges":[f"{r.get('start')} – {r.get('end')}" for s in (ipam.get("subnets") or []) for r in (s.get("ranges") or [])]}}

def _mapping_view(visible):
    """DNS zone and DHCP scope mapping of the visible deployment (state/mapping.json, written by `demo map`)."""
    if not visible: return None
    try: x=json.loads((WORKSPACE/"state"/"mapping.json").read_text())
    except (OSError,ValueError): return None
    space=x.get("ip_space")
    dep=visible.get("deployment_id") or ""
    if space and space not in (dep,"demo-"+dep): return None      # mapped for another deployment (the IP space is named after it; older releases used 'demo-<id>')
    return x

def _last_demo():
    """Per-module outcome of the newest `demo traffic` run (reports/demo-*/summary.json), without raw data."""
    try:
        files=sorted((WORKSPACE/"reports").glob("demo-*/summary.json"))
        if not files: return None
        x=json.loads(files[-1].read_text())
    except (OSError,ValueError): return None
    return {k:x.get(k) for k in ("started","finished","status","result","dry_run","assets","discovery")} | {
        "steps":[{"name":st.get("name"),"status":st.get("status"),"detail":st.get("detail")} for st in x.get("steps",[])]}

def insights_view():
    return {"discovery":_discovery_view(),"tide":_tide_view(),"runs":_runs_view(),"traffic":_traffic_view(),"last_demo":_last_demo()}

def _known_asset(asset_id):
    try:
        from asset_store import JSONAssetStore
        return JSONAssetStore(WORKSPACE/"state"/"assets.json").get(asset_id)
    except Exception:
        return None

def _data_inventory():
    def load(p):
        try: return json.loads(p.read_text())
        except Exception: return None
    a=load(WORKSPACE/"state"/"assets.json"); t=load(WORKSPACE/"state"/"tide_domains.json")
    return {"assets":len((a or {}).get("assets") or {}) if a else None,
            "tide_domains":len((t or {}).get("domains") or []) if t else None,
            "tide_fetched_at":(t or {}).get("fetched_at")}

def stop_job():
    global _current
    with _lock:
        if not _current or not _current.get("proc") or _current["proc"].poll() is not None: return False
        os.killpg(_current["proc"].pid, signal.SIGINT); return True

class H(BaseHTTPRequestHandler):
    def _json(self,obj,status=200):
        b=json.dumps(obj,default=str).encode(); self.send_response(status); self.send_header("Content-Type","application/json"); self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def _body(self):
        n=int(self.headers.get("Content-Length","0") or 0); return json.loads(self.rfile.read(n) or b"{}")
    def _refused(self,method):
        """Send an error and return True when the request fails the shared CSRF/Host guard, or names another runtime."""
        _request.admin=False
        why=web_guard.rejection(self.headers,method)
        if why: self._json({"error":why},403); return True
        if RUNTIME_TOKEN and urlparse(self.path).path.startswith("/api/"):
            import hmac
            if not hmac.compare_digest(self.headers.get(web_guard.RUNTIME_TOKEN_HEADER,""),RUNTIME_TOKEN):
                self._json({"error":"This workspace is managed by the Workspace Manager: open it there with its access code"},401); return True
            # Token proven: the request came through the Workspace Manager, which sets this header itself.
            _request.admin=self.headers.get(web_guard.ADMIN_HEADER)=="1"
        want=self.headers.get(web_guard.RUNTIME_HEADER)
        if want and want!=RUNTIME_ID:
            # Workspace Manager reached the wrong container (for example, a port collision): never act on it.
            self._json({"error":f"This is runtime {RUNTIME_ID or 'unknown'}, not {want}","runtime_id":RUNTIME_ID},409); return True
        return False
    def do_GET(self):
        path=urlparse(self.path).path
        if self._refused("GET"): return
        if path=="/api/health": return self._json({"ok":True,"runtime_id":RUNTIME_ID,"bind":"localhost","mode":"workspace","product":"Infoblox NIOS-XaaS Demo","se_identity":identity(),"customer":os.environ.get("INFOBLOX_DEMO_CUSTOMER",""),"account":_account(),"workspace":str(WORKSPACE),"portal":_portal_view(),"realms":REALM_CHOICES})
        if path=="/api/config": return self._json(get_config_view())
        if path=="/api/insights":
            # Tenant inventory and run results: shown only once an API key is configured for this session.
            if not (_session_api_key or os.environ.get("INFOBLOX_API_KEY")): return self._json({"locked":True})
            return self._json(insights_view())
        if path=="/api/state":
            local=_active_state(); authed=bool(_session_api_key or os.environ.get("INFOBLOX_API_KEY"))
            sv=_status_view(local,authed); rec=sv["reconciliation"]; visible=sv["visible"]
            return self._json({"se_identity":identity(),"customer":os.environ.get("INFOBLOX_DEMO_CUSTOMER",""),"account":_account(),"shared_identity":identity()=="ssm-user","deployment":visible,"ready_verified":sv["ready_verified"],"expiry":_expiry_view(local),"status_source":sv["status_source"],"verified_at":sv["verified_at"],"live":sv["live"],"local_record_detected":bool(local),"local_record_phase":(local or {}).get("phase") if authed else None,"reconciliation":rec,"job":_job_dict(_current),"readiness":_readiness,"credentials":{"infoblox_api_key_configured":authed},"config_exists":(WORKSPACE/"config.yaml").exists(),"portal":_portal_view(),"cleanup_enabled":CLEANUP_ENABLED,"pending_plan":_pending_plan() if authed else None,"cleanup_pending":_cleanup_pending_state() if authed else None,"data":_data_inventory() if visible else None,"mapping":_mapping_view(visible),"schedule":schedule_view()})
        if path in ("/","/index.html"): path="/index.html"
        f=(STATIC/path.lstrip("/")).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file(): self.send_error(404); return
        types={".html":"text/html; charset=utf-8",".js":"text/javascript; charset=utf-8",".css":"text/css; charset=utf-8",".svg":"image/svg+xml",".png":"image/png",".json":"application/json"}
        b=f.read_bytes(); c=types.get(f.suffix,"application/octet-stream")
        self.send_response(200); self.send_header("Content-Type",c); self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        path=urlparse(self.path).path
        if self._refused("POST"): return
        try:
            if path=="/api/job/stop": return self._json({"stopped":stop_job()})
            if path=="/api/credentials":
                global _session_api_key
                body=self._body(); key=str(body.get("infoblox_api_key") or "").strip()
                if not key: return self._json({"error":"Infoblox API key is required"},400)
                from demo_apikey import ApiKeyError, clean_api_key, key_hint
                try: key=clean_api_key(key)
                except ApiKeyError as e: return self._json({"error":str(e)},400)
                # The account behind the key labels the workspace (no customer name to type). A 401 means the key is
                # wrong and is refused; any other lookup failure keeps the key and only explains why there is no label.
                import demo_account
                warn=[key_hint(key)] if key_hint(key) else []; acct=None
                try:
                    acct=demo_account.save(WORKSPACE,demo_account.fetch(_portal_view().get("url"),key))
                except demo_account.AccountError as e:
                    if e.kind=="unauthorized": return self._json({"error":" ".join([str(e)]+warn)},401)
                    warn.append(str(e))
                except OSError as e: warn.append(f"Account details were read but could not be saved ({e.strerror})")
                _session_api_key=key
                return self._json({"configured":True,"persisted":False,"account":acct,"warning":" ".join(warn) or None})
            if path=="/api/readiness": return self._json(run_readiness())
            if path=="/api/schedule":
                b=self._body() or {}
                try: return self._json({"schedule":set_schedule(str(b.get("action") or ""),b.get("body"),b.get("every_minutes"),b.get("hours"))})
                except ValueError as e: return self._json({"error":str(e)},400)
            if path=="/api/schedule/stop": stop_schedule(); return self._json({"schedule":None})
            if path=="/api/expiry/extend":
                try: return self._json({"expiry":extend_expiry()})
                except ValueError as e: return self._json({"error":str(e)},400)
                except RuntimeError as e: return self._json({"error":str(e)},409)
            if path=="/api/config":
                try: return self._json(save_config((self._body() or {}).get("values")))
                except ValueError as e: return self._json({"error":str(e)},400)
            if path.startswith("/api/run/"):
                action=path.rsplit("/",1)[1]; body=self._body(); args=[]
                allowed={"setup","readiness","deploy","status","traffic","cleanup"}|TELEMETRY_ACTIONS
                if action not in allowed: return self._json({"error":"unsupported action"},400)
                if action=="readiness": return self._json(run_readiness(),200)
                if action in TELEMETRY_ACTIONS or action=="traffic":
                    g=traffic_gate()
                    if g: return self._json(g[1],g[0])
                    try: return self._json(launch_traffic(action,body),202)
                    except ValueError as e: return self._json({"error":str(e)},400)
                if action=="deploy":
                    # Backend-authoritative gate: never trust a previous browser readiness result.
                    gate=run_readiness()
                    resume=bool(body.get("resume")) and not body.get("new") and not body.get("dry_run")
                    blockers=resume_blockers(gate) if resume else ([] if gate.get("deployment_ready") else
                             [c for c in gate.get("checks",[]) if c.get("scope")=="deployment" and c.get("state")=="fail"])
                    if blockers:
                        return self._json({"error":"Resume blocked by backend prerequisite check" if resume else "Deployment blocked by backend prerequisite check","blockers":blockers},412)
                    if resume:
                        st=_active_state()
                        if not st: return self._json({"error":"No active deployment to resume in this workspace"},409)
                        rec=gate.get("reconciliation") or {}
                        if rec.get("state")!="verified":
                            return self._json({"error":"Resume blocked until existing deployment ownership/state is fully verified","reconciliation":rec},409)
                        # `demo deploy --deployment-id <active>` resumes exactly that deployment (same as `demo resume`);
                        # the job keeps action "deploy" so the GUI tracks its progress like any deploy run.
                        return self._json(start_job("deploy",["--deployment-id",st["deployment_id"]],label=f"Resume deployment {st['deployment_id']}",kind="deploy"),202)
                    rec=gate.get("reconciliation") or {}
                    if body.get("new") and rec.get("state") in {"verified","partial"}:
                        return self._json({"error":"Existing deployment record requires resume/review; new deployment blocked","reconciliation":rec},409)
                    if (not body.get("new")) and _active_state() and rec.get("state") != "verified":
                        return self._json({"error":"Resume blocked until existing deployment ownership/state is fully verified","reconciliation":rec},409)
                    if body.get("new"): args.append("--new")
                    if body.get("dry_run"): args.append("--dry-run")
                if action=="cleanup":
                    if not CLEANUP_ENABLED: return self._json({"error":CLEANUP_DISABLED,"cleanup_enabled":False},409)
                    st=_active_state() or _cleanup_pending_state(); expected=(st or {}).get("deployment_id")
                    if not expected or body.get("confirm_deployment_id") != expected: return self._json({"error":"cleanup confirmation must exactly match active deployment ID"},400)
                    args += ["--deployment-id", expected]
                plain="Deploy saved plan" if (not _active_state() and _pending_plan()) else "Resume / reconcile deployment"
                labels={"deploy":("Plan new NIOS-XaaS · dry run" if body.get("new") and body.get("dry_run") else "Deploy new NIOS-XaaS" if body.get("new") else plain+(" · dry run" if body.get("dry_run") else "")),
                        "cleanup":"Cleanup deployment","status":"Deployment status check","setup":"Initialize workspace"}
                return self._json(start_job(action,args,label=labels.get(action),kind="plan" if body.get("dry_run") else action),202)
            self.send_error(404)
        except RuntimeError as e: self._json({"error":str(e)},409)
        except Exception as e: self._json({"error":str(e)},500)
    def log_message(self,fmt,*args): pass

def serve(host="127.0.0.1",port=8787,pidfile=None):
    if host not in {"127.0.0.1","localhost","::1"} and os.environ.get("INFOBLOX_DEMO_ALLOW_REMOTE_WEB") != "1":
        raise RuntimeError("Refusing non-local web bind. Use SSM port forwarding. Set INFOBLOX_DEMO_ALLOW_REMOTE_WEB=1 only after adding external authentication/TLS.")
    secure_workspace(create=True)
    print("Infoblox NIOS-XaaS Demo")
    print("-" * 44)
    print(f"Web UI:      http://{host}:{port}")
    print(f"SE Identity: {identity()}" + (" (TEST/SHARED IDENTITY)" if identity() == "ssm-user" else ""))
    print("Access:      Localhost via authenticated SSM port forwarding")
    if identity() == "ssm-user":
        print("WARNING: generic ssm-user is suitable only for single-user testing.")
        print("         Production multi-SE mode requires SSO / SSM Run As.")
    _load_schedule(); threading.Thread(target=_schedule_loop,daemon=True,name="traffic-schedule").start()
    try:
        server=ThreadingHTTPServer((host,port),H)
    except OSError as e:
        if getattr(e, "errno", None)==98:
            raise RuntimeError(f"Web UI port {port} is already in use. Run: demo web status") from e
        raise
    def _shutdown(signum,frame):
        threading.Thread(target=server.shutdown,daemon=True).start()
    signal.signal(signal.SIGTERM,_shutdown); signal.signal(signal.SIGINT,_shutdown)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if pidfile:
            try:
                if Path(pidfile).exists() and Path(pidfile).read_text().strip()==str(os.getpid()): Path(pidfile).unlink()
            except Exception: pass
    return 0
