#!/usr/bin/env python3
"""
uIPAM demo, version 3: a customer-facing Universal IPAM demo with an operator-only verification layer.

THREE THINGS ARE KEPT SEPARATE
  seed       builds the lab fixtures. Dry run unless --yes. Records evidence for the run.
  verify     READ-ONLY against the tenant. Re-reads what seed created and updates the evidence.
  presenter  OFFLINE. Renders the customer script from evidence or a report. Makes no network calls at all.
  report     OFFLINE. Renders the operator verification report and checklist.

TWO VOCABULARIES ARE KEPT SEPARATE
  provenance (where the expectation came from)  prior test | documented | hypothesis
  status     (what THIS run established)        not run | request accepted | read-back confirmed | ui verified | failed
A create reply is only "request accepted". The script never says a thing is true until it has read it back.

SAFETY
  * Creates only DEMO- objects. Never touches existing customer objects or the displayed integrations.
  * Dry run is the default: writes need --yes.
  * Cleanup is separate, approval-gated, tied to one run id, and deletes only objects that run created.
  * Any transport error, 401, 403 or 5xx stops the run. It is never counted as a business refusal.
Use a LAB tenant. Check anything marked VERIFY in Swagger (https://csp.infoblox.com/apidoc).
"""
import argparse, datetime, ipaddress, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, uuid

VERSION = "3.1"
PREFIX = "DEMO-"
BASE_PREFIX = "DEMO-"          # every demo object of every SE starts with this; projected reports skip all of them
BASE_TAGS = {"demo": "uipam-federation-story"}
BASE = ""
KEY = ""

def configure(base=None, key=None):
    global BASE, KEY
    BASE = (base or os.environ.get("CSP_URL", "https://csp.infoblox.com")).rstrip("/")
    KEY = key if key is not None else os.environ.get("CSP_API_KEY", "")

def set_prefix(tag=""):
    """DEMO-<tag>- for one Demo Center deployment (tag = its short id), so two SEs in one tenant never share or reuse
    containers. Empty tag keeps the plain DEMO- names of the stand-alone kit."""
    global PREFIX
    tag = re.sub(r"[^A-Za-z0-9]", "", tag or "")[:12]
    PREFIX = BASE_PREFIX + (tag + "-" if tag else "")
    FX.update({k: PREFIX + v for k, v in FX_ROLES.items()})
    return PREFIX

def environment_of(base):
    host = urllib.parse.urlparse(base).hostname or ""
    return "mock" if host in ("127.0.0.1", "localhost", "::1") else "tenant"

# ---------------------------------------------------------------------------
# Endpoints. WORKED on a real tenant (created and deleted): realm, federated_block, overlapping_block, reserved_block, ip_space, address_block, subnet.
# Association by PATCH default_realms was ACCEPTED (HTTP 202) on a real tenant, which means "accepted", not "done".
# VERIFY: range, fixed_address, address (reservation), dhcp host lookup, delegation read-back.
EP = {
    "ip_space": "/api/ddi/v1/ipam/ip_space", "address_block": "/api/ddi/v1/ipam/address_block", "subnet": "/api/ddi/v1/ipam/subnet",
    "realm": "/api/ddi/v1/federation/federated_realm", "fed_block": "/api/ddi/v1/federation/federated_block",
    "ovl_block": "/api/ddi/v1/federation/overlapping_block", "res_block": "/api/ddi/v1/federation/reserved_block",
    "range": "/api/ddi/v1/ipam/range", "fixed": "/api/ddi/v1/dhcp/fixed_address", "address": "/api/ddi/v1/ipam/address",
    "dhcp_host": "/api/ddi/v1/dhcp/host", "delegation": "/api/ddi/v1/federation/delegation",
}
# Documented in a public community client (ibPS, Get-B1AddressBlockNextAvailable): a GET with cidr and count that RETURNS candidate blocks
# and takes no body. It does not create anything. Creating the block is a normal POST to /ipam/address_block.
NEXT_AVAILABLE_CANDIDATES = "/api/ddi/v1/{id}/nextavailableaddressblock"

# Fixture names, used by the presenter so the script and the lab cannot drift apart.
FX_ROLES = {"corp": "Corp", "acq": "Acq", "assess": "Assess", "west": "West", "east": "East", "plant": "Plant", "lab": "Lab",
            "copycorp": "CopyCorp", "copyacq": "CopyAcq"}
FX = {k: PREFIX + v for k, v in FX_ROLES.items()}

STATUS_RANK = {"failed": -1, "not run": 0, "request accepted": 1, "read-back confirmed": 2, "ui verified": 3}
LEGACY_BASIS = {"tested": "prior test", "documented": "documented", "untested": "hypothesis", "read-only": "documented", "prior test": "prior test", "hypothesis": "hypothesis"}

G = {"network": True, "writes": False, "dry": False}      # network/write guards, set per mode
ARGS = None
RUN = {}
CTX = {}
CUR = {"n": "", "uc": "", "story": ""}
SEQ = [0]
HTTP_LOG = []

def say(t=""): print(t, flush=True)

# ---------------------------------------------------------------------------
# HTTP layer with hard guards. Presenter and report modes switch the network off completely.
def http(method, path, body=None, query=None):
    if not G["network"]:
        raise RuntimeError("network access is disabled in this mode")
    if method != "GET" and not G["writes"]:
        if G["dry"]:
            say(f"      [dry-run] {method} {path}" + (f" {json.dumps(body)}" if body else "")); SEQ[0] += 1
            return 200, {"result": {"id": f"dry/{path.rstrip('/').split('/')[-1]}/{SEQ[0]}", "name": (body or {}).get("name", "")}}
        raise RuntimeError(f"write call {method} {path} blocked: this mode is read-only")
    url = BASE + path + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Token {KEY}"); req.add_header("Content-Type", "application/json")
    HTTP_LOG.append((method, path))
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            txt = r.read().decode(); return r.status, (json.loads(txt) if txt else {})
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try: return e.code, json.loads(txt)
        except Exception: return e.code, txt
    except Exception as e:
        return 0, str(e)

def msg(resp):
    if isinstance(resp, dict):
        err = resp.get("error")
        if isinstance(err, list) and err: return err[0].get("message", str(err[0]))
        if isinstance(err, dict): return err.get("message", str(err))
        return resp.get("message", json.dumps(resp)[:300])
    return str(resp)[:300]

def rid(resp):
    r = resp.get("result", resp) if isinstance(resp, dict) else {}
    return r.get("id") if isinstance(r, dict) else None

def get_obj(i):
    st, r = http("GET", f"/api/ddi/v1/{i}")
    res = r.get("result") if isinstance(r, dict) else None
    return st, (res if isinstance(res, dict) else None)

def find(key, name):
    st, resp = http("GET", EP[key], query={"_filter": f'name=="{name}"', "_limit": "5"})
    res = resp.get("results", []) if isinstance(resp, dict) else []
    return res[0]["id"] if res else None

def listing(key, flt=None, limit="1000"):
    q = {"_limit": limit}
    if flt: q["_filter"] = flt
    st, resp = http("GET", EP[key], query=q)
    return st, (resp.get("results", []) if isinstance(resp, dict) else [])

# ---------------------------------------------------------------------------
# Naming and payloads
def tags(site=None):
    d = dict(BASE_TAGS, usecase=f"u{CUR['n']}-{CUR['uc']}".lower())
    if site: d["site"] = site
    return d
def comment(): return f"uIPAM demo u{CUR['n']} {CUR['uc']}: {CUR['story']}"[:250]
def cn(role): return PREFIX + role
def ln(role): return f"u{CUR['n']}-{role}"

def p_realm(name, why): return {"name": name, "comment": why, "tags": dict(BASE_TAGS)}
def p_space(name, realms, why): return {"name": name, "comment": why, "tags": dict(BASE_TAGS), "default_realms": realms}
def p_net(cidr, space, name, site=None, extra=None):
    a, c = cidr.split("/"); d = {"address": a, "cidr": int(c), "space": space, "name": name, "comment": comment(), "tags": tags(site)}
    d.update(extra or {}); return d
def p_fedlike(cidr, realm, name):
    a, c = cidr.split("/"); return {"address": a, "cidr": int(c), "federated_realm": realm, "name": name, "comment": comment(), "tags": tags()}

# ---------------------------------------------------------------------------
# Evidence model
def now(): return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def new_run(mode, chapters):
    host = urllib.parse.urlparse(BASE).hostname or ""
    rid_ = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    return {"schema": 1, "tool_version": VERSION, "run_id": rid_, "mode": mode, "chapters": chapters, "created_at": now(),
            "tenant_host": host, "environment": environment_of(BASE), "steps": [], "ui_checks": [], "created": [], "facts": {}, "findings": []}

def out_path(name):
    d = ARGS.outdir if ARGS and getattr(ARGS, "outdir", None) else os.environ.get("DEMO_OUT", "out")
    os.makedirs(d, exist_ok=True); return os.path.join(d, name)

def write_text(path, text):
    with open(path, "w", encoding="utf-8") as f: f.write(text)

def read_json(path):
    with open(path, encoding="utf-8") as f: return json.load(f)

def save_evidence(run=None):
    run = run or RUN
    if G["dry"] or not run: return None
    p = out_path(f"evidence_{run['run_id']}.json"); write_text(p, json.dumps(run, indent=1)); return p

def load_evidence(ref):
    if ref and os.path.isfile(ref): return read_json(ref)
    d = os.environ.get("DEMO_OUT", "out") if not (ARGS and getattr(ARGS, "outdir", None)) else ARGS.outdir
    if ref in (None, "", "latest"):
        cands = sorted([f for f in os.listdir(d) if f.startswith("evidence_") and f.endswith(".json")]) if os.path.isdir(d) else []
        if not cands: raise SystemExit(f"no evidence files found in {d}")
        return read_json(os.path.join(d, cands[-1]))
    p = os.path.join(d, f"evidence_{ref}.json")
    if not os.path.isfile(p): raise SystemExit(f"no evidence for run {ref} in {d}")
    return read_json(p)

def ui_check(cid, text):
    if not any(c["id"] == cid for c in RUN["ui_checks"]): RUN["ui_checks"].append({"id": cid, "text": _rename(text)})

def record_created(kind, key, body, resp, label=None):
    i = rid(resp)
    if i and not G["dry"]:
        RUN["created"].append({"kind": kind, "id": i, "name": label or body.get("name", ""), "run": RUN["run_id"]}); save_evidence()

def create(kind, key, body, label=None):
    st, resp = http("POST", EP[key], body)
    if 0 < st < 400: record_created(kind, key, body, resp, label)
    return st, resp

def object_label(o):
    """The name cleanup compares: 'name', or for an IPAM address the first entry of 'names'."""
    if o.get("name"): return o["name"]
    names = o.get("names") or []
    return (names[0] or {}).get("name", "") if names and isinstance(names[0], dict) else ""

def ensure(kind, key, name, body):
    """Idempotent container creation. A reused container belongs to an earlier run and is never deleted by this one."""
    if not G["dry"]:
        i = find(key, name)
        if i: return i
    st, resp = create(kind, key, body)
    if st == 0 or st >= 400 or not rid(resp): raise SystemExit(f"cannot create {kind} {name}: HTTP {st} {msg(resp)}")
    return rid(resp)

# ---------------------------------------------------------------------------
# Read-back. Specs are stored in the evidence so verify mode can repeat them later with GET only.
def run_readback(spec):
    """Return (state, note). state: confirmed | unconfirmed | contradicted."""
    kind = spec.get("kind")
    if kind == "exists":
        st, o = get_obj(spec["id"])
        if st != 200 or not o: return "unconfirmed", f"read-back returned {st}"
        for k, v in (spec.get("fields") or {}).items():
            if o.get(k) != v: return "contradicted", f"read-back {k}={o.get(k)!r}, expected {v!r}"
        return "confirmed", "object read back"
    if kind == "absent":
        i = find(spec["key"], spec["name"])
        return ("contradicted", "an object with that name exists despite the refusal") if i else ("confirmed", "no such object on read-back")
    if kind == "assoc":
        deadline = time.time() + float(spec.get("wait", 60)); last = ""
        while True:
            st, sp = get_obj(spec["space"]); dr = (sp or {}).get("default_realms") or [] if st == 200 else []
            seen, oks = False, []
            for s in spec.get("subnets", []):
                st2, o = get_obj(s)
                if st2 == 200 and o is not None and "federated_realms" in o:
                    seen = True; oks.append(spec["realm"] in (o.get("federated_realms") or []))
            if spec["realm"] in dr and seen and all(oks): return "confirmed", "the space and its subnet records show the realm"
            last = f"space default_realms {'has' if spec['realm'] in dr else 'lacks'} the realm; subnet federated_realms {'seen' if seen else 'not returned'}"
            if time.time() >= deadline: break
            time.sleep(float(spec.get("interval", 5)))
        if spec["realm"] in (dr if st == 200 else []) and not seen:
            return "unconfirmed", "the space was updated, but subnet-level association cannot be observed through the API. Confirm in the UI. " + last
        return "unconfirmed", "association still pending at the timeout. " + last
    if kind == "candidates":
        st, r = http("GET", NEXT_AVAILABLE_CANDIDATES.format(id=spec["parent"]), None, query={"cidr": str(spec["cidr"]), "count": str(spec.get("count", 1))})
        items = (r.get("results") if isinstance(r, dict) else None) or []
        return ("confirmed", f"{len(items)} candidate block(s) returned") if st == 200 and items else ("unconfirmed", f"the candidate list call returned {st} with {len(items)} item(s): {msg(r) if st >= 400 else 'empty list'}")
    return "unconfirmed", "no read-back defined"

def spec_for(expect, outcome, resp, verify):
    if not verify: return None
    if outcome == "accepted":
        i = rid(resp)
        if verify.get("assoc"): return dict(kind="assoc", **verify["assoc"], wait=ARGS.readback_wait, interval=ARGS.readback_interval)
        if verify.get("candidates"): return dict(kind="candidates", **verify["candidates"])
        return {"kind": "exists", "id": i, "fields": verify.get("fields")} if i else None
    if outcome == "refused" and verify.get("absent"): return {"kind": "absent", "key": verify["absent"][0], "name": verify["absent"][1]}
    return None

def fatal(status, resp):
    if status in (0, 401, 403) or status >= 500:
        raise SystemExit(f"STOP: HTTP {status} is not a business refusal ({msg(resp)}). Check the URL, the API key and the tenant, then retry.")

def run_step(sid, desc, op, expect, prov, needle=None, verify=None, note=""):
    """expect: ok | refused | observe. prov: prior test | documented | hypothesis. verify: dict describing the read-back."""
    say(f"  - {desc}")
    rec = {"sid": sid, "use_case": CUR["n"], "desc": desc, "expect": expect, "provenance": prov, "outcome": "", "status": "not run",
           "http": None, "message": "", "needle": needle, "met": None, "readback": "", "note": note, "spec": None}
    status, resp = op()
    if G["dry"]:
        rec["outcome"] = "dry run"; RUN["steps"].append(rec); say(f"      dry run, nothing sent. expectation: {expect} (provenance: {prov})"); return status, resp
    fatal(status, resp)
    refused = status >= 400
    rec["http"] = status; rec["outcome"] = "refused" if refused else "accepted"; rec["message"] = msg(resp) if refused else ""
    if expect == "observe": met = True
    elif expect == "refused": met = refused and (not needle or needle.lower() in rec["message"].lower())
    else: met = not refused
    if expect == "refused" and refused and needle and not met: rec["note"] = (rec["note"] + " Refused for a DIFFERENT reason than expected.").strip()
    rec["met"] = met
    rec["status"] = "request accepted" if met else "failed"
    spec = spec_for(expect, rec["outcome"], resp, verify)
    if met and spec:
        rec["spec"] = spec
        state, rb = run_readback(spec)
        rec["readback"] = rb
        if state == "confirmed": rec["status"] = "read-back confirmed"
        elif state == "contradicted": rec["status"] = "failed"; rec["met"] = False
    elif met and not spec: rec["readback"] = "no read-back defined for this step"
    RUN["steps"].append(rec); save_evidence()
    flag = "ok" if rec["met"] else "FINDING"
    say(f"      expected {expect}; observed {rec['outcome']} (HTTP {status}){' - ' + rec['message'] if rec['message'] else ''}")
    say(f"      status: {rec['status']}" + (f" ({rec['readback']})" if rec["readback"] else "") + f"   provenance: {prov}   [{flag}]" + (f"\n      ** {rec['note']}" if rec['note'] else ""))
    return status, resp

def check_step(sid, desc, passed, note, prov, expect="ok"):
    """A client-side, read-only check (no API write). Recorded as evidence like any other step."""
    say(f"  - {desc}")
    rec = {"sid": sid, "use_case": CUR["n"], "desc": desc, "expect": expect, "provenance": prov, "outcome": "observed", "status": "read-back confirmed" if passed else "failed",
           "http": None, "message": "", "needle": None, "met": bool(passed), "readback": note, "note": "", "spec": None}
    if G["dry"]: rec["status"] = "not run"; rec["outcome"] = "dry run"
    RUN["steps"].append(rec); save_evidence(); say(f"      {rec['status']}: {note}"); return rec

def chapter(n, uc, title, story):
    CUR.update({"n": n, "uc": uc, "story": title})
    say(); say("=" * 78); say(f"USE CASE {n} [{uc}]: {title}"); say("=" * 78)
    for line in story.strip().splitlines(): say("  " + line.strip())
    if str(n).isdigit(): say(f"  Leaf objects are named u{n}-<role> and tagged usecase=u{n}-{uc.lower()}.")
    say()

# ---------------------------------------------------------------------------
# Fixtures and use cases. Every step has a stable id (sid) that the presenter looks up.
def setup():
    """The container footprint: realms Corp and Acq, IP spaces West, East, Plant (in realms) and Lab (no realm). Idempotent."""
    CUR.update({"n": "0", "uc": "setup", "story": "containers"})
    CTX["corp"] = ensure("realm", "realm", cn("Corp"), p_realm(cn("Corp"), "uIPAM demo: the main company realm"))
    CTX["acq"] = ensure("realm", "realm", cn("Acq"), p_realm(cn("Acq"), "uIPAM demo: the acquired company or second customer"))
    CTX["west"] = ensure("ip_space", "ip_space", cn("West"), p_space(cn("West"), [CTX["corp"]], "uIPAM demo: site West, in Corp"))
    CTX["east"] = ensure("ip_space", "ip_space", cn("East"), p_space(cn("East"), [CTX["corp"]], "uIPAM demo: site East, in Corp"))
    CTX["plant"] = ensure("ip_space", "ip_space", cn("Plant"), p_space(cn("Plant"), [CTX["acq"]], "uIPAM demo: the acquired plant, in Acq"))
    CTX["lab"] = ensure("ip_space", "ip_space", cn("Lab"), p_space(cn("Lab"), [], "uIPAM demo: control IP space with NO realm"))

def net_step(sid, desc, cidr, space, role, expect, prov, site=None, extra=None, needle=None):
    a, c = cidr.split("/")
    name = ln(role)
    return run_step(sid, desc, lambda: create("subnet", "subnet", p_net(cidr, CTX[space], name, site, extra)), expect, prov, needle,
                    verify={"fields": {"address": a, "cidr": int(c)}, "absent": ("subnet", name)})

def blk_step(sid, desc, kind, cidr, realm_key, role, expect, prov, needle=None):
    a, c = cidr.split("/"); name = ln(role)
    return run_step(sid, desc, lambda: create(kind, kind, p_fedlike(cidr, CTX[realm_key], name)), expect, prov, needle,
                    verify={"fields": {"address": a, "cidr": int(c)}, "absent": (kind, name)})

def u1():
    chapter("1", "Tree", "Sites in one realm",
        """Two sites each keep their own IP space and manage their own subnets, so nobody sees the whole picture.
        West and East share the realm DEMO-Corp. Network view shows one combined tree. Address Space view shows two separate IP spaces.""")
    net_step("u1.west_lan", "West creates 10.10.1.0/24", "10.10.1.0/24", "west", "west-lan", "ok", "prior test", "west")
    net_step("u1.east_lan", "East creates 10.10.2.0/24", "10.10.2.0/24", "east", "east-lan", "ok", "prior test", "east")
    ui_check("ui.s2.corp_tree", "Network view, DEMO-Corp: 10.10.1.0/24 under DEMO-West and 10.10.2.0/24 under DEMO-East")

def u2():
    chapter("2", "Refusal", "The realm refuses a manual duplicate",
        """West and East are DIFFERENT IP spaces, but they share one realm. Different IP spaces normally do not police each other.
        Inside a realm, every network that lands gets a delegation, so a second claim on the same CIDR is refused.
        DEMO-Lab is a different IP space that is NOT in the realm, and it accepts the same range. That proves the realm does the refusing.
        The same range twice inside one IP space is refused by the IP space, with a different message.""")
    reuse = None
    if not G["dry"]:
        for nm_ in ("u1-west-lan", "u2-west-lan"):
            i = find("subnet", nm_)
            if i: reuse = (nm_, i); break
    if reuse:
        st, o = get_obj(reuse[1]); ok = st == 200 and o is not None and o.get("cidr") == 24 and o.get("address") == "10.10.1.0"
        check_step("u2.west_lan", "West already owns 10.10.1.0/24 (reusing " + reuse[0] + ", not recreated)", ok, "existing subnet read back" if ok else "the existing subnet did not read back as 10.10.1.0/24", "prior test")
    else:
        net_step("u2.west_lan", "West creates 10.10.1.0/24", "10.10.1.0/24", "west", "west-lan", "ok", "prior test", "west")
    net_step("u2.east_dup", "East (different IP space, SAME realm) creates 10.10.1.0/24", "10.10.1.0/24", "east", "east-dup", "refused", "prior test", needle="delegation")
    net_step("u2.lab_copy", "Lab (different IP space, NO realm) creates 10.10.1.0/24", "10.10.1.0/24", "lab", "lab-copy", "ok", "prior test", "lab")
    net_step("u2.west_dup", "West creates 10.10.1.0/24 a second time (SAME IP space)", "10.10.1.0/24", "west", "west-dup", "refused", "prior test", needle="contained")
    ui_check("ui.s2.guardrail", "In the UI, Add Subnet 10.10.1.0/24 in DEMO-East is refused with a message naming an existing delegation")
    say("  Two different messages: 'conflicts with existing block `delegation`' (the realm) and 'cannot be inserted because it would be contained into' (the IP space).")

def u3():
    chapter("3", "Overlap", "Declare intentional overlap first",
        """Stores reuse 192.168.1.0/24 and never route to each other. We declare 192.168.0.0/16 overlapping BEFORE the copies exist.
        Then the opposite: a duplicate that already exists cannot be declared afterwards, so you choose a different option.""")
    blk_step("u3.stores", "Declare overlapping block 192.168.0.0/16 in Corp", "ovl_block", "192.168.0.0/16", "corp", "stores", "ok", "prior test")
    net_step("u3.store_west", "West creates 192.168.1.0/24", "192.168.1.0/24", "west", "store-west", "ok", "prior test", "west")
    net_step("u3.store_east", "East creates 192.168.1.0/24 (a copy)", "192.168.1.0/24", "east", "store-east", "ok", "prior test", "east")
    net_step("u3.late_lan", "West creates 10.10.5.0/24", "10.10.5.0/24", "west", "late-lan", "ok", "prior test", "west")
    blk_step("u3.too_late", "Declare an overlapping block on 10.10.5.0/24 afterwards", "ovl_block", "10.10.5.0/24", "corp", "too-late", "refused", "prior test", needle="delegation")
    ui_check("ui.s2.reuse_no_indicator", "Network view, DEMO-Corp: 192.168.1.0/24 under DEMO-West and DEMO-East with NO overlap indicator")

def u4():
    chapter("4", "Reserved", "A reserved block", """10.250.0.0/16 is held for a migration. We reserve it, then someone tries to create a subnet inside.""")
    blk_step("u4.hold", "Declare reserved block 10.250.0.0/16 in Corp", "res_block", "10.250.0.0/16", "corp", "hold", "ok", "prior test")
    net_step("u4.inside", "West creates 10.250.1.0/24 inside it (observed, not assumed)", "10.250.1.0/24", "west", "inside", "observe", "prior test", "west")
    rec = RUN["steps"][-1]
    if rec["outcome"] == "refused": say("  Observed: the manual create was refused. That is one observation on this tenant. It is not proof that every provider or discovery path refuses.")
    elif rec["outcome"] == "accepted": say("  Observed: the manual create was ACCEPTED. Look for a flag in the UI and record it. Do not present the reserved block as a hard stop.")
    ui_check("ui.s3.reserved_attempt", "In the UI, Add Subnet 10.250.1.0/24 in DEMO-West: read what happens inside the reserved block")

def fed_covering(cidr):
    st, rows = listing("fed_block")
    net = ipaddress.ip_network(cidr)
    return [r for r in rows if r.get("federated_realm") == CTX["corp"] and net.subnet_of(ipaddress.ip_network(f"{r['address']}/{r['cidr']}"))]

def u5():
    chapter("5", "NextAvail", "Planned allocation: federated block, parent blocks and the optional next-available call",
        """Setup order matters, so it is tested separately from request syntax. The federated block is created FIRST and is strictly larger than its parent.
        An earlier run tried to create a federated block on the exact prefix of an existing parent block and was refused because that prefix already had a delegation.
        Parent B (10.211.1.0/24) sits inside the federated block 10.211.0.0/16. Parent A (10.210.1.0/24) has no federated block.
        The next-available API call is optional and operator-only (--next-available). It is a GET that returns candidates and takes no body.""")
    blk_step("u5.supply", "Declare federated block 10.211.0.0/16 in Corp (created BEFORE its parent block)", "fed_block", "10.211.0.0/16", "corp", "supply", "ok", "prior test")
    st, resp = net_step_block("u5.parent_fed", "West creates parent address block 10.211.1.0/24 inside the federated block", "10.211.1.0/24", "parent-fed")
    parent_b = rid(resp) if isinstance(resp, dict) else None
    st, resp = net_step_block("u5.parent_nofed", "West creates parent address block 10.210.1.0/24 (no federated block covers it)", "10.210.1.0/24", "parent-nofed")
    parent_a = rid(resp) if isinstance(resp, dict) else None
    if not G["dry"]:
        cov_b, cov_a = fed_covering("10.211.1.0/24"), fed_covering("10.210.1.0/24")
        check_step("u5.prereq_fed", "Prerequisite check: a federated block covers parent B", bool(cov_b), f"{len(cov_b)} covering federated block(s) in DEMO-Corp", "documented")
        check_step("u5.prereq_nofed", "Prerequisite check: no federated block covers parent A", not cov_a, f"{len(cov_a)} covering federated block(s) in DEMO-Corp", "documented")
    else:
        check_step("u5.prereq_fed", "Prerequisite check: a federated block covers parent B", True, "dry run", "documented")
        check_step("u5.prereq_nofed", "Prerequisite check: no federated block covers parent A", True, "dry run", "documented")
    if not ARGS.next_available:
        say("  Optional branch skipped. Add --next-available to list candidates through the API (read-only GET, then one create).")
        RUN["facts"]["next_available"] = "not run"
        return
    def cand(parent): return lambda: http("GET", NEXT_AVAILABLE_CANDIDATES.format(id=parent), None, query={"cidr": "26", "count": "1"})
    st, r = run_step("u5.na_syntax", "REQUEST SYNTAX: list the next available /26 under parent B (prerequisite satisfied)", cand(parent_b), "ok", "documented",
                     verify={"candidates": {"parent": parent_b, "cidr": 26, "count": 1}})
    items = (r.get("results") if isinstance(r, dict) else None) or []
    run_step("u5.na_nofed", "PREREQUISITE: list the next available /26 under parent A (no federated block). Observed, not assumed", cand(parent_a), "observe", "hypothesis")
    if items:
        c = items[0]
        run_step("u5.na_create", f"Create the first candidate {c.get('address')}/{c.get('cidr')} under parent B with a normal create call",
                 lambda: create("address_block", "address_block", p_net(f"{c['address']}/{c['cidr']}", CTX["west"], ln("alloc"), "west")), "ok", "documented",
                 verify={"fields": {"address": c["address"], "cidr": int(c["cidr"])}, "absent": ("address_block", ln("alloc"))})
    ui_check("ui.s3.na_ui_compare", "In the UI, try Add Address Block with Get next available under parent A and parent B and compare with the API result")
    RUN["facts"]["next_available"] = "run"

def net_step_block(sid, desc, cidr, role):
    a, c = cidr.split("/"); name = ln(role)
    return run_step(sid, desc, lambda: create("address_block", "address_block", p_net(cidr, CTX["west"], name, "west")), "ok", "prior test",
                    verify={"fields": {"address": a, "cidr": int(c)}, "absent": ("address_block", name)})

def u6():
    chapter("6", "TwoRealms", "Two realms, two rulebooks",
        """The deal has closed. That does not mean the networks are ready to connect.
        Corp and Acq are separate realms, so each is its own uniqueness scope. West and the Plant both use 198.51.100.0/26 and both are accepted.
        The policies disagree: Corp RESERVES 203.0.113.192/26 to protect capacity, while Acq declares it OVERLAPPING for isolated sites.
        A realm gives no routing isolation, security boundary or customer separation by itself.""")
    net_step("u6.corp_nyc", "West (Corp) creates 198.51.100.0/26", "198.51.100.0/26", "west", "corp-nyc", "ok", "prior test", "west")
    net_step("u6.acq_plant", "Plant (Acq, a different realm) creates the same 198.51.100.0/26", "198.51.100.0/26", "plant", "acq-plant", "ok", "hypothesis", "plant")
    blk_step("u6.corp_reserve", "Corp reserves 203.0.113.192/26", "res_block", "203.0.113.192/26", "corp", "corp-reserve", "ok", "prior test")
    blk_step("u6.acq_overlap", "Acq declares the same 203.0.113.192/26 as OVERLAPPING", "ovl_block", "203.0.113.192/26", "acq", "acq-overlap", "ok", "hypothesis")
    ui_check("ui.s4.two_realms", "Network view: DEMO-Corp and DEMO-Acq side by side show 198.51.100.0/26 with different IP spaces, and opposite policies on 203.0.113.192/26")

def delegation_readback(realm_id, cidr):
    """Best effort and read-only. The delegation endpoint is not verified, so an unavailable answer is recorded, not assumed."""
    st, rows = listing("delegation")
    if st != 200: return False, f"the delegation list is not available through the API (answer {st})"
    a, c = cidr.split("/")
    hit = [r for r in rows if r.get("federated_realm") == realm_id and r.get("address") == a and r.get("cidr") == int(c)]
    return bool(hit), (f"delegation {cidr} read back" if hit else f"no delegation for {cidr} listed")

def u7():
    chapter("7", "Merge", "Merger assessment on disposable copies",
        """We rehearse the reconciliation on COPIES, never on a populated source space. Two lab IP spaces start with no realm and each holds 198.51.100.0/26.
        We associate both with an assessment realm. The association request is ACCEPTED first and completes later, so we read it back before calling it proof.
        Then we model the fix: West keeps its prefix, and the plant workload is modeled onto 203.0.113.64/26 from the planned 203.0.113.0/25.
        Do not add an overlapping block just to hide this conflict. No cutover is executed here.""")
    assess = ensure("realm", "realm", cn("Assess"), p_realm(cn("Assess"), "uIPAM demo: assessment scope for disposable copies"))
    cc = ensure("ip_space", "ip_space", cn("CopyCorp"), p_space(cn("CopyCorp"), [], "uIPAM demo: disposable copy of the corporate side"))
    ca = ensure("ip_space", "ip_space", cn("CopyAcq"), p_space(cn("CopyAcq"), [], "uIPAM demo: disposable copy of the acquired side"))
    CTX.update({"assess": assess, "copycorp": cc, "copyacq": ca})
    _, r1 = net_step("u7.copy_corp", "Corporate copy creates 198.51.100.0/26 (no realm yet)", "198.51.100.0/26", "copycorp", "copy-corp", "ok", "prior test", "copycorp")
    _, r2 = net_step("u7.copy_acq", "Acquired copy creates the same 198.51.100.0/26 (no realm yet)", "198.51.100.0/26", "copyacq", "copy-acq", "ok", "prior test", "copyacq")
    s1, s2 = (rid(r1) if isinstance(r1, dict) else None), (rid(r2) if isinstance(r2, dict) else None)
    for sid, key, sub, label in (("u7.assoc_corp", "copycorp", s1, "Corporate copy"), ("u7.assoc_acq", "copyacq", s2, "Acquired copy")):
        run_step(sid, f"Associate the {label} with the assessment realm. The request is accepted first, so read the association back",
                 lambda key=key: http("PATCH", f"/api/ddi/v1/{CTX[key]}", {"default_realms": [assess]}), "ok", "hypothesis",
                 verify={"assoc": {"space": CTX[key], "realm": assess, "subnets": [sub] if sub else []}})
    ui_check("ui.s4.assessment_indicator", "Network view, DEMO-Assess: 198.51.100.0/26 appears under both copies with an overlap indicator")
    ui_check("ui.s4.replacement_owner", "Network view, DEMO-Assess: the federated block 203.0.113.0/25 and subnet 203.0.113.64/26 under DEMO-CopyAcq, with the owner shown in the details panel")
    blk_step("u7.plan", "Declare federated block 203.0.113.0/25 in the assessment realm as the planning range", "fed_block", "203.0.113.0/25", "assess", "plan", "ok", "documented")
    _, r3 = net_step("u7.replacement", "The acquired copy is modeled onto the replacement 203.0.113.64/26", "203.0.113.64/26", "copyacq", "replacement", "ok", "hypothesis", "copyacq")
    if not G["dry"] and isinstance(r3, dict) and rid(r3):
        found, note = delegation_readback(assess, "203.0.113.64/26")
        RUN["facts"]["delegation_203_0_113_64"] = {"found": found, "note": note}
        say(f"      delegation read-back: {note}")
    say("  Checkpoints before any real cutover (not executed): DNS, DHCP scopes and reservations, static assignments, routing, firewall rules, application validation, rollback.")

def dhcp_host_id():
    if not ARGS.dhcp_host: return None
    i = find("dhcp_host", ARGS.dhcp_host) if not G["dry"] else None
    if not i and not G["dry"]: say(f"      DHCP host '{ARGS.dhcp_host}' not found. Continuing without a DHCP host, so there will be no leases.")
    return i

def u8():
    chapter("8", "DHCP", "Range, fixed address and reservation (leases only if a lab server serves the scope)",
        """One subnet carries the configured data the filters need: a DHCP range, a fixed address and a reservation.
        Real leases and live utilization exist only if an authorized lab DHCP server serves the scope AND leases are confirmed.
        This script does not generate or simulate DHCP traffic unless you pass --lease-cmd yourself.""")
    host = dhcp_host_id()
    RUN["facts"]["dhcp_host"] = ARGS.dhcp_host or None; RUN["facts"]["dhcp_host_resolved"] = bool(host)
    st, resp = net_step("u8.dhcp_lan", "West creates 10.10.8.0/24" + (" served by " + ARGS.dhcp_host if host else " (no DHCP host assigned)"), "10.10.8.0/24", "west", "dhcp-lan", "ok", "prior test", "west", {"dhcp_host": host} if host else None)
    if not G["dry"] and st >= 400: return
    CTX["dhcp_subnet"] = rid(resp) if isinstance(resp, dict) else None
    ex = lambda a, c: {"fields": None, "absent": None}
    run_step("u8.range", "Create DHCP range 10.10.8.100 to 10.10.8.200", lambda: create("range", "range", {"start": "10.10.8.100", "end": "10.10.8.200", "space": CTX["west"], "name": ln("range"), "comment": comment(), "tags": tags("west")}), "ok", "hypothesis", verify={"fields": None, "absent": ("range", ln("range"))})
    run_step("u8.fixed", "Create fixed address 10.10.8.10", lambda: create("fixed", "fixed", {"address": "10.10.8.10", "ip_space": CTX["west"], "match_type": "mac", "match_value": "00:00:5e:00:53:10", "name": ln("fixed"), "comment": comment(), "tags": tags("west")}), "ok", "hypothesis", verify={"fields": None, "absent": ("fixed", ln("fixed"))})
    run_step("u8.reserved", "Create reservation 10.10.8.20", lambda: create("address", "address", {"address": "10.10.8.20", "space": CTX["west"], "comment": comment(), "tags": tags("west"), "names": [{"name": ln("reserved"), "type": "user"}]}, label=ln("reserved")), "ok", "hypothesis", verify={"fields": None})
    if ARGS.lease_cmd:
        cmd = ARGS.lease_cmd.format(subnet="10.10.8.0/24", giaddr="10.10.8.1", start="10.10.8.100", end="10.10.8.200", host=ARGS.dhcp_host or "")
        say(f"    running YOUR lease command (opt-in): {cmd}")
        if G["dry"]: say("    [dry-run] not executed")
        else:
            rc = subprocess.run(cmd, shell=True).returncode; say(f"    exit code {rc}"); time.sleep(20)
    RUN["facts"]["leases"] = "not confirmed"
    say("  Leases are NOT counted as confirmed by this script. Confirm them in the UI and record that in the attestation file (leases_confirmed).")
    ui_check("ui.s5.leases", "Only if a lab server serves 10.10.8.0/24: Leased addresses and utilization are visible and confirmed")

RECIPES = [
    ("Which ranges are managed here and which were discovered?", "Subnet Usage IS IPAM, then Subnet Usage IS Discovered", "seen in the tenant's filter picker and tables"),
    ("Where else does this CIDR exist, and who owns it?", "Subnet IS 10.10.1.0/24, then read the IP SPACE and REALM columns", "seen in the tenant: one row per IP space"),
    ("Which rollout or site should I review?", "Subnet Tags IS usecase:u3-overlap, or Subnet Tags IS site:west", "documented, rehearse before presenting"),
    ("Which subnets or pools need a closer look?", "Subnet IPv4 Utilization at or above a threshold, versus Type IS Range AND Range IPv4 Utilization", "fields seen in the picker, behavior needs leases"),
    ("What is held as a fixed address, a reservation or a pool?", "IP Address Usage IS Fixed Address, Reservation or DHCP Range, with Subnet IS 10.10.8.0/24", "values seen in the tenant"),
]

def uf():
    chapter("F", "Filters", "Filter recipes for this data", "No API calls. These are the recipes the presenter script uses, with how well each is supported.")
    for q, f, how in RECIPES: say(f"  {q:<60} {f}\n  {'':<60} support: {how}")

def up():
    chapter("P", "Projected", "Projected spaces (read-only report)", "Reads your projected IP spaces and reports prefixes in more than one, and whether the repeats are distinct objects. Creates nothing.")
    pat = [p.strip().lower() for p in (ARGS.projected_filter or "").split(",") if p.strip()]
    st, spaces = listing("ip_space")
    chosen = [s for s in spaces if not s.get("name", "").startswith(BASE_PREFIX) and (not pat or any(p in s.get("name", "").lower() for p in pat))]
    say(f"  {len(spaces)} IP spaces in the tenant, {len(chosen)} selected by the filter {pat or '(none)'}")
    seen = {}
    for s in chosen:
        st2, rows = listing("subnet", f'space=="{s["id"]}"')
        for n in rows: seen.setdefault(f'{n.get("address")}/{n.get("cidr")}', []).append({"name": s.get("name"), "id": s["id"]})
    dups = [{"prefix": k, "spaces": v, "distinct": len({x["id"] for x in v}) == len(v)} for k, v in sorted(seen.items()) if len(v) > 1]
    RUN["facts"]["projected"] = {"filter": pat, "spaces_selected": len(chosen), "duplicates": dups}
    say(f"  {len(dups)} prefixes appear in more than one selected IP space:")
    for d in dups[:40]: say(f"    {d['prefix']:<20} {', '.join(x['name'] for x in d['spaces'])}   distinct objects: {d['distinct']}")
    CUR.update({"n": "P"})
    RUN["steps"].append({"sid": "uP.report", "use_case": "P", "desc": "Report duplicates across projected IP spaces (read-only)", "expect": "observe", "provenance": "documented", "outcome": "observed",
                         "status": "read-back confirmed", "http": None, "message": "", "needle": None, "met": True, "readback": f"{len(dups)} duplicate prefix(es)", "note": "", "spec": None})
    ui_check("ui.s1.repeated_prefix_distinct", "Address Space view: the repeated prefix opens as distinct objects under different IP spaces and sources")
    ui_check("ui.s1.drill", "Address Space view: provider, IP space, address block and subnet drill-down works for the providers you will show")
    save_evidence()

CHAPTERS = {"1": u1, "2": u2, "3": u3, "4": u4, "5": u5, "6": u6, "7": u7, "8": u8, "F": uf, "P": up}

# ---------------------------------------------------------------------------
# Evidence reading, legacy report import, reconciliation
class Ev:
    def __init__(self, run, attest=None):
        self.run = run; self.attest = attest or {}
        self.steps = {s["sid"]: s for s in run.get("steps", []) if s.get("sid")}
        self.ui_done = set(self.attest.get("ui_verified", []))
    def mock(self): return self.run.get("environment") == "mock"
    def step(self, sid): return self.steps.get(sid)
    def confirmed(self, sid, outcome=None):
        s = self.steps.get(sid)
        if not s or s["status"] == "failed": return False
        if outcome == "accepted" and s["outcome"] not in ("accepted", "observed"): return False
        if outcome == "refused" and s["outcome"] != "refused": return False
        return STATUS_RANK.get(s["status"], 0) >= STATUS_RANK["read-back confirmed"]
    def ui(self, cid): return cid in self.ui_done
    def fact(self, k, d=None): return self.run.get("facts", {}).get(k, d)
    def outcome(self, sid): s = self.steps.get(sid); return s["outcome"] if s else None

def proof_state(ev, data=(), refused=(), ui=()):
    if ev.mock(): return "REHEARSAL DATA ONLY"
    if not (data or refused or ui): return "OPERATOR CHECK"
    if not all(ev.confirmed(s, "accepted") for s in data) or not all(ev.confirmed(s, "refused") for s in refused): return "NOT VERIFIED THIS RUN: USE FALLBACK"
    return "CONFIRMED THIS RUN" if all(ev.ui(u) for u in ui) else "UI CHECK REQUIRED"

# Legacy step descriptions to stable step ids, keyed by use case so "West creates ..." is not ambiguous.
LEGACY_MAP = [
    ("1", r"^West creates", "u1.west_lan", None), ("1", r"^East creates", "u1.east_lan", None),
    ("2", r"^West creates(?!.*second)", "u2.west_lan", None), ("2", r"^East .*SAME realm", "u2.east_dup", "delegation"),
    ("2", r"^Lab ", "u2.lab_copy", None), ("2", r"second time", "u2.west_dup", "contained"),
    ("3", r"^Declare overlapping block 192\.168", "u3.stores", None), ("3", r"^West creates 192\.168", "u3.store_west", None),
    ("3", r"^East creates 192\.168", "u3.store_east", None), ("3", r"^West creates 10\.10\.5", "u3.late_lan", None),
    ("3", r"^Declare an overlapping block on", "u3.too_late", "delegation"),
    ("4", r"^Declare reserved", "u4.hold", None), ("4", r"inside", "u4.inside", None),
    ("5", r"NO federated block", "u5.legacy_na_nofed", "Federated"), ("5", r"^Declare federated block", "u5.legacy_supply", None),
    ("5", r"now with the federated block", "u5.legacy_na_1", None), ("5", r"once more", "u5.legacy_na_2", None),
    ("6", r"^West \(Corp\)", "u6.corp_nyc", None), ("6", r"^Plant \(Acq", "u6.acq_plant", None),
    ("6", r"^Corp reserves", "u6.corp_reserve", None), ("6", r"^Acq declares", "u6.acq_overlap", None),
    ("7", r"planning range", "u7.legacy_plan", None), ("7", r"^Associate", "u7.legacy_assoc_plant", None), ("7", r"replacement", "u7.legacy_replacement", None),
    ("8", r"DHCP range", "u8.range", None), ("8", r"fixed address", "u8.fixed", None), ("8", r"reservation", "u8.reserved", None), ("8", r"^West creates", "u8.dhcp_lan", None),
]

def parse_legacy_report(text):
    """Import an older demo_report.md. Nothing in it was read back, so no step can exceed 'request accepted'. Refusals are re-judged by message."""
    run = {"schema": 1, "tool_version": "legacy", "run_id": "legacy-report", "mode": "imported", "chapters": [], "created_at": "", "tenant_host": "", "environment": "tenant",
           "steps": [], "ui_checks": [], "created": [], "facts": {}, "findings": [], "legacy": {"summary": None, "rows": 0, "matched": 0}}
    m = re.search(r"<!--\s*facts:\s*(\{.*?\})\s*-->", text)
    if m:
        try: run["facts"].update(json.loads(m.group(1)))
        except Exception: pass
    m = re.search(r"(\d+) of (\d+) steps matched", text)
    if m: run["legacy"]["summary"] = f"{m.group(1)} of {m.group(2)}"
    cols = None
    for line in text.splitlines():
        if not line.startswith("|"): continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if "step" in low and "expected" in low: cols = {n: i for i, n in enumerate(low)}; continue
        if cols is None or set(cells[0]) <= set("-: "): continue
        g = lambda n: cells[cols[n]] if n in cols and cols[n] < len(cells) else ""
        uc = re.sub(r"[^0-9]", "", g("use case") or g("ch") or "")
        desc, expected, actual = g("step"), g("expected"), g("actual")
        http_s, basis, mt, message = g("http"), g("basis"), g("match"), g("message")
        sid, needle = None, None
        for u, pat, s_, nd in LEGACY_MAP:
            if u == uc and re.search(pat, desc): sid, needle = s_, nd; break
        sid = sid or f"u{uc}.{re.sub(r'[^a-z0-9]+', '_', desc.lower())[:28]}"
        legacy_ok = mt.lower() in ("yes", "match", "observed", "matched")
        run["legacy"]["rows"] += 1; run["legacy"]["matched"] += 1 if legacy_ok else 0
        try: code = int(re.sub(r"\D", "", http_s)) if http_s else None
        except ValueError: code = None
        refused = actual.lower() == "refused" or (code is not None and code >= 400)
        met = legacy_ok; note = ""
        if expected == "refused" and refused and needle and needle.lower() not in message.lower():
            met = False; note = "Re-judged: the legacy report counted this refusal as a match, but its message does not mention the expected reason."
        run["steps"].append({"sid": sid, "use_case": uc, "desc": desc, "expect": expected, "provenance": LEGACY_BASIS.get(basis.lower(), "hypothesis"),
               "outcome": "refused" if refused else "accepted", "status": "request accepted" if met else "failed", "http": code, "message": message if refused else "",
               "needle": needle, "met": met, "readback": "none: imported from a report", "note": note, "spec": None, "legacy_match": legacy_ok})
    return run

def reconcile(run):
    """Findings the operator must see. Customer text never contains these."""
    ev = Ev(run); f = []
    if run.get("environment") == "mock": f.append(("warning", "The evidence comes from an offline mock, not a tenant. It rehearses the script and proves nothing about the product."))
    for s in run["steps"]:
        if s["status"] == "failed": f.append(("failed", f"{s['sid']}: {s['desc']}. Observed {s['outcome']}{' (HTTP ' + str(s['http']) + ')' if s.get('http') else ''}: {s['message'] or s['readback']} {s['note']}".strip()))
    if run.get("legacy", {}).get("summary"):
        rj = sum(1 for s in run["steps"] if s["met"]); f.append(("summary", f"The imported report said {run['legacy']['summary']} steps matched. Re-judged by message and with nothing read back, {rj} of {len(run['steps'])} still stand, and none is read-back confirmed."))
    r = ev.step("u4.inside")
    if r:
        if r["outcome"] == "refused":
            f.append(("reconciled", "Reserved block: the manual create of 10.250.1.0/24 was REFUSED in this run. Older reports label this case 'untested' and add 'not yet known whether refused or only flagged'. The observation supersedes that wording. It is one observation on one tenant. Say 'refused in this lab', never 'every provider or discovery path refuses'."))
        elif r["outcome"] == "accepted":
            f.append(("reconciled", "Reserved block: the manual create was ACCEPTED. Look for a flag in the UI. Do not present the reserved block as a hard stop."))
    for sid in ("u7.assoc_corp", "u7.assoc_acq", "u7.legacy_assoc_plant"):
        s = ev.step(sid)
        if s and s["status"] != "read-back confirmed" and s["status"] != "ui verified":
            f.append(("pending", f"{sid}: the association request was accepted{' (HTTP ' + str(s['http']) + ')' if s.get('http') else ''}, which means ACCEPTED, not completed. Final association is not confirmed. {s['readback']} Do not call it live proof until the read-back and the overlap indicator are confirmed."))
    if ev.step("u5.legacy_na_nofed") or ev.step("u5.legacy_na_1"):
        f.append(("reconciled", "Next available (earlier run): the calls were answered with 'body is not allowed'. That is a request-syntax problem. It did not test the missing-Federated-Block behavior, so the refusal on the no-federated-block parent was a wrong-reason match."))
        f.append(("reconciled", "Federated block (earlier run): creating 10.210.0.0/16 was refused because that exact prefix already had a delegation from the parent block created just before. This is a setup-order problem. The revised fixture creates the federated block first and makes it strictly larger than its parent."))
    if ev.step("u8.dhcp_lan") and not ev.fact("dhcp_host"):
        f.append(("fallback", "No DHCP host is assigned to 10.10.8.0/24 and no leases are confirmed. Show configured range, fixed address and reservation only. Live utilization is not staged."))
    return f

# ---------------------------------------------------------------------------
# Presenter content. One source of truth: the same beats drive the customer script and the operator checklist.
def beat(bid, title, say, show, must, fallback, value, data=(), refused=(), ui=(), transition=None, extra=None):
    return dict(id=bid, title=title, say=say, show=show, must=must, fallback=fallback, value=value, data=list(data), refused=list(refused), ui=list(ui), transition=transition, extra=extra)

def _tenant_hooks(beats, ev):
    """Scene 1 names only what the tenant's projected report showed; without one it speaks generally."""
    dup = next((d for d in ((ev.fact("projected") or {}).get("duplicates") or []) if d.get("distinct")), None)
    b11, b12 = beats
    b11["say"][2] = "I will name only the providers this tenant actually shows."
    b11["show"] = "IPAM, View: Address Space. Expand only two or three providers that are visible in this tenant. Drill from provider to IP space to address block, then find the subnet in the detail table."
    if dup:
        names = [x["name"] for x in dup["spaces"]][:3]
        b12["say"][0] = f"Notice that {dup['prefix']} appears in more than one IP space."
        b12["show"] = f"Open the {dup['prefix']} block under {', '.join(names)}, and read the IP space name and source in the details panel."
        b12["must"] = f"{dup['prefix']} is listed under more than one IP space and each opens as a distinct object. This view does not show a shared realm, real reachability or authoritative ownership, so claim none of those."
    else:
        b12["say"][0] = "A prefix can show up in more than one source."
        b12["show"] = "Run the read-only projected report (chapter P) first, then open a repeated prefix under each IP space it names and read the source in the details panel."
        b12["must"] = "A prefix from the projected report is listed under more than one IP space and each opens as a distinct object."
    return beats

def _rename(obj):
    """Static text names the plain DEMO- fixtures; rewrite them to this run's per-deployment names."""
    if PREFIX == BASE_PREFIX: return obj
    pat = re.compile(r"\bDEMO-(" + "|".join(sorted(FX_ROLES.values(), key=len, reverse=True)) + r")\b")
    if isinstance(obj, str): return pat.sub(lambda m: PREFIX + m.group(1), obj)
    if isinstance(obj, list): return [_rename(x) for x in obj]
    if isinstance(obj, tuple): return tuple(_rename(x) for x in obj)
    if isinstance(obj, dict): return {k: _rename(v) for k, v in obj.items()}
    return obj

def scenes(ev):
    sc = _scenes(ev)
    _tenant_hooks(sc[1]["beats"], ev)
    return _rename(sc)

def _scenes(ev):
    rs = ev.step("u4.inside")
    reserved = rs["outcome"] if rs and STATUS_RANK.get(rs["status"], 0) >= STATUS_RANK["read-back confirmed"] else None   # only a read-back observation may be stated as a fact
    s32 = {"refused": ["The 10.250.0.0/16 range is held back for a future project.", "When someone tries to create a subnet inside it by hand, the attempt is refused in this lab.", "That is one confirmed behavior in this scope, not a promise for every provider or discovery path."],
           "accepted": ["The 10.250.0.0/16 range is marked as held back for a future project.", "In this lab a manual create inside it was accepted, so we read the flag rather than assume a block.", "Treat the reserved block as a visible policy marker until the behavior is confirmed."]}.get(
           reserved, ["The 10.250.0.0/16 range is marked as held back for a future project.", "Anyone looking at the plan sees it is not available.", "I will not claim what happens on a manual create until we have checked it in this scope."])
    leased = ev.attest.get("leases_confirmed") and ev.fact("dhcp_host_resolved")
    s52 = ["Two utilization measures answer different questions: subnet utilization covers the whole subnet, range utilization covers the DHCP pool only.",
           "Unused addresses is a display setting. It shows addresses with no record in IPAM, not proof they are unused on the wire."]
    s52 += (["Here the leases are served by an authorized lab server and confirmed, so we can read live usage and utilization."] if leased else
            ["In this lab the subnet has a configured range, a fixed address and a reservation, but live leases are not staged, so I will not show live utilization."])
    return [
      {"id": "S0", "title": "The question", "minutes": "0.5", "beats": [beat("0", "Open with the decision",
        ["Before we connect a new site or cloud network, can we answer who owns this prefix, whether it conflicts, and what we can safely allocate?", "I will answer that on screen with one story.", "West and East run the corporate network, cloud teams add capacity, and an acquired plant will eventually need shared services."],
        "Portal landing page with IPAM open. No clicks yet.", "The portal is signed in to the lab tenant and IPAM loads.", "If the portal is slow, keep the fixture map from the operator pack open and talk to it.",
        "The audience hears the three decisions we will make: ownership, conflict and safe allocation.", transition="Let us start with the first one: finding the right network.")]},
      {"id": "S1", "title": "Find the right network without opening five consoles", "minutes": "2", "beats": [
        beat("1.1", "Provider grouping keeps source context",
          ["Your teams already think in sources: this controller, that site, this platform.", "So Address Space groups networks by provider and keeps that context.", "Here are Aruba EdgeConnect, Cisco Meraki, Fortinet FortiManager, Juniper Mist and NIOS-X.", "I will open two of them and drill down to one subnet."],
          "IPAM, View: Address Space. Expand only two or three providers (suggested: Fortinet FortiManager, Cisco Meraki, NIOS-X). Drill from provider to IP space to address block, then find the subnet in the detail table.",
          "The providers you name are visible, and the drill path reaches a subnet in the detail table.", "If a provider is missing from this tenant, name only the ones that are visible and say the same grouping applies to whatever sources are connected.",
          "Start an investigation in the right controller, site or platform context, with fewer console hops.", ui=["ui.s1.drill"]),
        beat("1.2", "A repeated prefix, checked before we say more",
          ["Notice that 10.17.0.0/16 appears more than once under FortiManager.", "Before I say anything about it, I will check whether these are the same object or different ones.", "I will open each and read the IP space and the source."],
          "Expand the FortiManager IP spaces (for example acme-syd-fw-001, acme-syd-sdwan-001 and acme-syd-sdwan-002). Open the 10.17.0.0/16 block under each and read the IP space name and source in the details panel.",
          "10.17.0.0/16 is listed under more than one FortiManager IP space and each opens as a distinct object. This view does not show a shared realm, real reachability or authoritative ownership, so claim none of those.",
          "If the prefix is not repeated, or it is the same object shown twice, drop the hook and say: a prefix can show up in more than one source, and this is how we check where each one came from.",
          "Know whether a repeated prefix is one network or several sources reporting similar ranges, before anyone acts on it.", ui=["ui.s1.repeated_prefix_distinct"],
          transition="Now that we know where a prefix came from, can we see whether it conflicts with the address plan?")]},
      {"id": "S2", "title": "Turn source inventory into one view for address decisions", "minutes": "3.5", "beats": [
        beat("2.1", "One shared view",
          ["Address Space answers where something came from.", "Network view answers how it fits our plan.", "West and East run the corporate network. They keep separate IP spaces and owners inside one shared realm, so one view covers observed and managed address space."],
          f"Switch View to Network. Expand realm {FX['corp']}. Show 10.10.1.0/24 under IP space {FX['west']} and 10.10.2.0/24 under {FX['east']}. Hover the realm and blocks to read their types. Cloud: say that supported multi-cloud contexts can join a shared realm, and label it illustrative unless you have a rehearsed cloud realm.",
          f"{FX['corp']} lists both subnets, each under its own IP space.", "Show Address Space for the two IP spaces, then describe Network view from the fixture map. Do not say every source is writable, complete or authoritative.",
          "One place to check a proposed range against the plan without losing which team owns each piece.", data=["u1.west_lan", "u1.east_lan"], ui=["ui.s2.corp_tree"]),
        beat("2.2", "Meaning one: a candidate conflict",
          ["When existing networks from independent spaces are brought into one scope, an identical or contained prefix is a candidate conflict.", "It is a prompt to compare owners and routing intent, not an automatic error.", "It surfaces when spaces are associated, or when supported discovery reports them. Here is a rehearsed association."],
          f"Network view, realm {FX['assess']}. Show 198.51.100.0/26 under {FX['copycorp']} and {FX['copyacq']} with the overlap indicator. Hover the indicator to read the other space involved.",
          "Both copies show the prefix inside the assessment realm, and the overlap indicator is visible. The association must be complete, not merely requested.",
          "Do not simulate discovery with a managed create. Show the labeled offline CIDR comparison in this pack, or a screenshot from a verified rehearsal, and say plainly that it is a rehearsal.",
          "Know which overlaps already exist in the data you are consolidating, and who to ask about each.", data=["u7.copy_corp", "u7.copy_acq", "u7.assoc_corp", "u7.assoc_acq"], ui=["ui.s4.assessment_indicator"]),
        beat("2.3", "Meaning two: a guardrail against a new conflict",
          ["West already owns 10.10.1.0/24 inside the corporate realm.", "If East tries to claim the same range by hand, the shared scope refuses it.", f"The independent Lab space sits outside that scope, so it can hold the range. The guardrail is the shared realm, not the individual spaces."],
          f"Network view, {FX['corp']}. In IPAM, try Add Subnet 10.10.1.0/24 in IP space {FX['east']} and read the refusal that names an existing delegation. Then open IP space {FX['lab']} (no realm) and show it holds 10.10.1.0/24.",
          "East's attempt is refused with a message naming an existing delegation, and the Lab space holds the same prefix.", "Do not retry live if it is slow. Read the recorded message from the operator report and show the Lab space.",
          "Stop a new conflict at creation time, and place intentionally independent spaces outside the shared scope.", data=["u2.lab_copy"], refused=["u2.east_dup"], ui=["ui.s2.guardrail"]),
        beat("2.4", "Meaning three: intentional reuse",
          ["Sometimes reuse is by design, for isolated networks that will never route to each other.", "West and East both use 192.168.1.0/24, because an Overlapping Block covering it was declared first.", "Declaring that exception after a duplicate exists is refused, so order matters. Renumbering is one option, not the only one, and the realm itself does not isolate anything."],
          f"Network view, {FX['corp']}. Show Overlapping Block 192.168.0.0/16 (u3-stores) with 192.168.1.0/24 under {FX['west']} (u3-store-west) and {FX['east']} (u3-store-east) and no overlap indicator. Contrast: 10.10.5.0/24 (u3-late-lan) in {FX['west']}; try to declare an Overlapping Block on it and read the refusal.",
          "192.168.1.0/24 appears under both spaces with no overlap indicator, and the late declaration on 10.10.5.0/24 is refused.",
          "If the indicator is unexpectedly present, do not explain it away. Say the exception must be declared first, and show the operator report.",
          "Record deliberate reuse as an explicit exception that NetOps owns, instead of a warning people learn to ignore.", data=["u3.stores", "u3.store_west", "u3.store_east"], refused=["u3.too_late"], ui=["ui.s2.reuse_no_indicator"],
          transition="So we can tell conflicts, guardrails and exceptions apart. Next: when a team asks for space, what can they use, who owns it, and what stays off-limits?")]},
      {"id": "S3", "title": "Decide what teams can use, what they own and what stays off-limits", "minutes": "3", "beats": [
        beat("3.1", "Four objects, four answers",
          ["A team asks for space for a new branch or cloud workload.", "Before approving, you need four answers: what range is planned for allocation, who owns a slice, what is held back, and where reuse is an explicit exception.", "Those are a Federated Block, a Delegation, a Reserved Block and an Overlapping Block."],
          f"Network view, {FX['corp']}. Hover to read the types: Federated Block 10.211.0.0/16 (u5-supply), Reserved Block 10.250.0.0/16 (u4-hold), Overlapping Block 192.168.0.0/16 (u3-stores). Open the details panel of each to read prefix, scope, owner and policy.",
          "Each block shows its type, prefix, scope and policy in the details panel.", "Use the static preview below, labeled as a rehearsed preview, and say so.",
          "Approve or decline a request with the prefix, scope, owner and policy in front of you.", data=["u5.supply", "u4.hold", "u3.stores"], ui=["ui.s3.type_tooltips"],
          extra={"preview": [("10.211.0.0/16", "DEMO-Corp", "planned allocation range", "Federated Block"), ("10.250.0.0/16", "DEMO-Corp", "held back for a future project", "Reserved Block"), ("192.168.0.0/16", "DEMO-Corp", "isolated reuse by exception", "Overlapping Block")]}),
        beat("3.2", "What stays off-limits", s32,
          f"Select 10.250.0.0/16 and read its type. In IPAM, try Add Subnet 10.250.1.0/24 in {FX['west']} and read the result.",
          "The reserved block is visible and the manual attempt gives the result you are about to describe.", "If the live attempt is slow or differs, say only that the range is held back, and show the operator report. Say 'unallocated in this confirmed scope', never 'guaranteed free on the network'.",
          "Protect ranges for planned projects, and offer only space that is unallocated in a confirmed scope.", data=["u4.hold"], ui=["ui.s3.reserved_attempt"]),
        beat("3.3", "Who owns the slice",
          ["Once space is allocated, you can see who owns that slice.", "Here is a slice inside the planned range 10.211.0.0/16, owned by the West IP space.", "When you offer the next range, say it is unallocated in this confirmed scope, because the wire can still hold surprises."],
          f"Network view: expand Federated Block 10.211.0.0/16 and select 10.211.1.0/24 (u5-parent-fed). Read its owner IP space ({FX['west']}). If no separate delegation node is shown, use the static preview.",
          "The slice sits inside the federated block and shows West as its owner.", "Use the rehearsed static preview: prefix 10.211.1.0/24, scope DEMO-Corp, owner DEMO-West, policy: inside the planned federated range.",
          "Name an owner for every allocated slice before the next request arrives.", data=["u5.supply", "u5.parent_fed"], ui=["ui.s3.delegation_visible"],
          transition="We can now plan and allocate. The same view helps when a whole company arrives.")]},
      {"id": "S4", "title": "An acquisition closes before the networks are ready to connect", "minutes": "3", "beats": [
        beat("4.1", "Two realms, two rulebooks",
          ["The deal has closed, but that does not mean the networks are ready to connect.", "The corporate and acquired realms are separate, so each team keeps operating while NetOps builds the plan.", "West and the Plant both use 198.51.100.0/26, and their rules differ: Corp reserves 203.0.113.192/26 while Acq allows isolated reuse of it."],
          f"Network view: open {FX['corp']} and {FX['acq']} side by side. Show 198.51.100.0/26 under {FX['west']} (u6-corp-nyc) and {FX['plant']} (u6-acq-plant). Show 203.0.113.192/26 as Reserved Block u6-corp-reserve in Corp and Overlapping Block u6-acq-overlap in Acq.",
          "The same prefix shows in both realms with different IP spaces, and the two policies differ.", "Describe it from the fixture map. Do not call realms routing, security or multi-customer isolation controls.",
          "Two address plans coexist, each with its owner's rules intact, until a decision is made.", data=["u6.corp_nyc", "u6.acq_plant", "u6.corp_reserve", "u6.acq_overlap"], ui=["ui.s4.two_realms"]),
        beat("4.2", "A conflict register from rehearsed copies",
          ["To plan the integration we rehearse on disposable copies, never on a live source.", "In a shared assessment scope the same prefix shows twice, with both owners.", "That gives NetOps a conflict register to work from."],
          f"Network view: {FX['assess']}. Show 198.51.100.0/26 under {FX['copycorp']} and {FX['copyacq']} with the overlap indicator. Then show the conflict register below.",
          "The association is complete (not merely requested), both subnet records are present, and the indicator is visible.", "Use the labeled offline CIDR comparison or a screenshot from a verified rehearsal. Never reassign a populated source space live just for the story.",
          "See every conflict with its owners and an accountable team before anyone connects anything.", data=["u7.copy_corp", "u7.copy_acq", "u7.assoc_corp", "u7.assoc_acq"], ui=["ui.s4.assessment_indicator"],
          extra={"register": [("198.51.100.0/26", "West (Corp)", "Plant (Acq)", "Renumber the plant for direct connectivity", "NetOps with Plant IT"),
                              ("203.0.113.192/26", "Corp (reserved)", "Acq (reuse allowed)", "Keep isolated until the policies are reconciled. Scoped NAT only if NetOps approves", "NetOps and Security")]}),
        beat("4.3", "Decide, then model the fix",
          ["For each conflict there are three honest options: keep it isolated, evaluate temporary scoped NAT with NetOps, or renumber for direct connectivity.", "Here West keeps its prefix and the plant is modeled onto 203.0.113.64/26 from the planned 203.0.113.0/25.", "A real cutover also needs DNS, DHCP, routing, firewall rules, application validation and rollback, and we run none of that here."],
          f"Network view: {FX['assess']}. Show Federated Block 203.0.113.0/25 (u7-plan) and subnet 203.0.113.64/26 (u7-replacement) under {FX['copyacq']}. Read the owner in the details panel.",
          "The planned range and the replacement subnet exist, with the acquired copy as owner.", "Use the modeled preview: current 198.51.100.0/26 maps to planned 203.0.113.64/26, owner DEMO-CopyAcq, scope DEMO-Assess, source range 203.0.113.0/25. Label it modeled.",
          "A phased integration plan with named owners, not an automatic merger.", data=["u7.plan", "u7.replacement"], ui=["ui.s4.replacement_owner"],
          transition="The same view helps with day-to-day work.")]},
      {"id": "S5", "title": "Run the network day to day without combing through every subnet", "minutes": "2", "beats": [
        beat("5.1", "Filters as answers to work questions",
          ["Filters answer work questions, not features.", "Which ranges are managed here and which were discovered?", "Where else does this prefix exist, who owns it, and which rollout should I review?", "I will answer three of them."],
          "Filter bar. Clear stale chips first. (a) Subnet Usage IS IPAM, then Discovered. (b) Subnet IS 10.10.1.0/24, then read the IP SPACE and REALM columns. (c) Subnet Tags IS usecase:u3-overlap, or site:west.",
          "Each filter returns rows that answer its question.", "If the tag filter does not return the fixtures, answer (c) with Subnet Realm instead and describe tags as the way to mark a rollout.",
          "Answer where else a prefix exists, who owns it and what needs review in a few clicks.", data=["u1.west_lan", "u2.lab_copy"], ui=["ui.s5.filters_rehearsed"]),
        beat("5.2", "Utilization and static holds", s52,
          f"Address Space, {FX['west']}, 10.10.8.0/24. Filter IP Address Usage IS Fixed Address, Reservation or DHCP Range. " + ("Then IP Address Usage IS Leased, Subnet IPv4 Utilization and Range IPv4 Utilization." if leased else "Do not open the utilization views as if they were live."),
          "The configured range, fixed address and reservation are listed." + (" Leases and utilization are visible and confirmed." if leased else ""), "If these objects are missing, show the filter recipes and say the data was not staged.",
          "Prioritize pools and subnets that need a closer look, using the right scope for each measure.", data=["u8.range", "u8.fixed", "u8.reserved"], ui=["ui.s5.leases"] if leased else [])]},
    ]

def say_clean(text):
    """Customer text must not carry transport codes or test assertions."""
    return not re.search(r"HTTP\s*\d{3}|\bMATCH\b|\bDIFFERS\b|expected refused|expected ok|\bassert", text)

def render_presenter(run, attest=None):
    ev = Ev(run, attest); L = []
    L += ["# Universal IPAM demo: presenter script", "",
          f"Core demo: about 12 minutes. Audience: network architects, NetOps leads and cloud network teams. Fictional story: West and East, cloud capacity, and an acquired plant.", ""]
    if ev.mock(): L += ["> **Rehearsal data only.** The evidence behind this script comes from an offline mock, not a tenant. Every PROOF tag below says so. Do not present any of it as tenant proof.", ""]
    if run.get("mode") == "imported": L += ["> **Imported report.** The evidence was read from an older report. Nothing in it was read back, so no PROOF below can be marked confirmed.", ""]
    L += [f"Evidence: run `{run.get('run_id')}`, environment `{run.get('environment')}`. PROOF tags: **CONFIRMED THIS RUN** means the data was read back and the UI check was attested. **UI CHECK REQUIRED** means the data is confirmed and you must look at the screen first. **NOT VERIFIED THIS RUN: USE FALLBACK** means use the fallback line. **OPERATOR CHECK** means there is no run data to confirm, so check it yourself.", ""]
    for sc in scenes(ev):
        L += [f"## {sc['id']}. {sc['title']} (about {sc['minutes']} min)" if sc["id"] != "S0" else f"## Opening: {sc['title']} (about {sc['minutes']} min)", ""]
        for b in sc["beats"]:
            tag = proof_state(ev, b["data"], b["refused"], b["ui"])
            L += [f"### {b['id']}  {b['title']}", "", "**SAY**", ""] + [f"> {s}" for s in b["say"]] + ["", f"**SHOW**  {b['show']}", "", f"**PROOF**  `[{tag}]`", f"- Must be visible: {b['must']}", f"- Fallback: {b['fallback']}", "", f"**VALUE**  {b['value']}", ""]
            ex = b.get("extra") or {}
            if ex.get("preview"):
                L += ["Static preview (rehearsed, label it as such):", "", "| Prefix | Scope | Meaning | Type |", "|---|---|---|---|"] + [f"| {a} | {b_} | {c} | {d} |" for a, b_, c, d in ex["preview"]] + [""]
            if ex.get("register"):
                L += ["Conflict register (illustrative teams):", "", "| Prefix | Owner A | Owner B | Disposition | Accountable team |", "|---|---|---|---|---|"] + [f"| {' | '.join(r)} |" for r in ex["register"]] + [""]
            if b.get("transition"): L += [f"*Transition:* {b['transition']}", ""]
    L += ["## Close", "", "**SAY**", "", "> We found the network in its source context, checked it against the shared plan, decided who could allocate it, then used the same view to plan an acquisition and prioritize daily work.", "",
          "**30-second recap**", "", "- Fewer console hops: start from the source you already know.", "- Clear ownership: every slice and every exception has a named owner.", "- Safer allocation decisions: offer only space that is unallocated in a confirmed scope.",
          "- Earlier conflict review: see overlaps before networks are connected, not after.", "", "No quantified savings are claimed.", ""]
    L += ["## Optional operator-only branch: Get next available", "",
          "Not part of the core demo. Run it only after the operator has verified it in an approved lab. Say nothing about it on stage unless the operator report shows it read back.", ""]
    na = ev.fact("next_available")
    L += [f"State in this evidence: **{na if na else 'not run'}**. See the operator report for the plan and the evidence.", ""]
    L += ["## Technical appendix", "", "### A1. Two different refusals, side by side", "",
          "| Situation | What the product says |", "|---|---|", "| Same range in a different IP space inside one realm | the CIDR range conflicts with an existing block of type delegation |",
          "| Same range twice inside one IP space | the subnet cannot be inserted because it would be contained into the existing subnet |", "",
          "### A2. Filter recipes and how well each is supported", ""] + [f"- {q}  `{f}`  (support: {h})" for q, f, h in RECIPES] + [""]
    L += ["### A3. Utilization scope", "", "- Subnet IPv4 Utilization covers the whole subnet.", "- Range IPv4 Utilization covers the DHCP pool only.", "- Unused addresses is a display setting, not proof an address is unused on the wire.", "",
          "### A4. Fixture map", "", "| Name | What it is |", "|---|---|"] + [f"| {FX[k]} | {d} |" for k, d in (("corp", "main company realm"), ("acq", "acquired company realm"), ("assess", "assessment realm for disposable copies"), ("west", "site West IP space, in Corp"), ("east", "site East IP space, in Corp"), ("plant", "acquired plant IP space, in Acq"), ("lab", "control IP space with no realm"), ("copycorp", "disposable copy of the corporate side"), ("copyacq", "disposable copy of the acquired side"))] + [""]
    text = "\n".join(L)
    if not say_clean(text): raise AssertionError("presenter text contains a transport code or a test assertion")
    return text

# ---------------------------------------------------------------------------
# Operator report and checklist (separate from the customer script)
def all_ui_ids():
    ids = []
    for sc in scenes(Ev({"steps": [], "facts": {}})):
        for b in sc["beats"]:
            for u in b["ui"]:
                if u not in ids: ids.append(u)
    for extra in ("ui.s3.reserved_attempt", "ui.s3.na_ui_compare", "ui.s5.leases"):
        if extra not in ids: ids.append(extra)
    return ids

def render_operator(run, attest=None):
    ev = Ev(run, attest); steps = run["steps"]; L = []
    met = sum(1 for s in steps if s.get("met")); total = len(steps)
    counts = {}
    for s in steps: counts[s["status"]] = counts.get(s["status"], 0) + 1
    L += ["# Operator verification report", "", f"Run `{run.get('run_id')}` | environment `{run.get('environment')}` | tenant host `{run.get('tenant_host') or 'unknown'}` | mode `{run.get('mode')}` | tool `{run.get('tool_version')}`", "",
          "This report is for the operator. It is not a customer headline.", "",
          "## 1. Operator summary", "", f"- {met} of {total} steps met their expectation.",
          "- Status counts: " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())), ""]
    if run.get("legacy", {}).get("summary"): L += [f"- The imported report said {run['legacy']['summary']}. That count is an operator finding and was re-judged below.", ""]
    L += ["## 2. How to read this", "", "- **Provenance** says where the expectation came from: `prior test`, `documented` or `hypothesis`.",
          "- **Status** says what THIS run established: `not run`, `request accepted`, `read-back confirmed`, `ui verified` (set only by your attestation file), `failed`.",
          "- A create reply is `request accepted`. For a refusal, `request accepted` means the server answered with the refusal we are recording. Only a read-back makes either `read-back confirmed`.",
          "- An association request is accepted first and completes later. It is not proof until it is read back and the indicator is seen.", ""]
    L += ["## 3. Findings and reconciliations", ""]
    fs = reconcile(run)
    L += [f"- **{k}**: {t}" for k, t in fs] if fs else ["- None."]
    L += ["", "## 4. Steps", "", "| Use case | Step id | Step | Provenance | Expected | Observed | Status | HTTP | Message or read-back | Note |", "|---|---|---|---|---|---|---|---|---|---|"]
    for s in steps:
        L.append(f"| {s.get('use_case')} | {s['sid']} | {s['desc']} | {s['provenance']} | {s['expect']} | {s['outcome']} | {s['status']} | {s.get('http') or ''} | {(s['message'] or s.get('readback') or '').replace('|', '/')[:110]} | {s.get('note', '').replace('|', '/')[:90]} |")
    L += ["", "## 5. Per-scene verification checklist", "", "Tick the UI items by adding their ids to the attestation file (`ui_verified`). The presenter script reads that file.", ""]
    for sc in scenes(ev):
        for b in sc["beats"]:
            L += [f"### {b['id']} {b['title']}  -> `{proof_state(ev, b['data'], b['refused'], b['ui'])}`", ""]
            for sid in b["data"] + b["refused"]:
                s = ev.step(sid); want = "refused" if sid in b["refused"] else "accepted"
                L.append(f"- [{'x' if ev.confirmed(sid, want) else ' '}] data `{sid}` ({want}): {('status ' + s['status'] + ', observed ' + s['outcome']) if s else 'not in this evidence'}")
            for u in b["ui"]:
                txt = next((c["text"] for c in run.get("ui_checks", []) if c["id"] == u), u)
                L.append(f"- [{'x' if ev.ui(u) else ' '}] ui `{u}`: {txt}")
            L.append(f"- Fallback if not verified: {b['fallback']}")
            L.append("")
    L += ["## 6. Optional branch: Get next available", "",
          "**What the evidence supports.** A public community client for this API (ibPS, `Get-B1AddressBlockNextAvailable`) calls `GET /api/ddi/v1/<address block id>/nextavailableaddressblock?cidr=<size>&count=<n>` with no body and reads a `results` list. That call LISTS candidates. It creates nothing. Creating the block is a normal `POST /ipam/address_block` using a returned candidate. This is documented in a community source, not verified against your tenant's Swagger.", "",
          "**What the earlier run did and did not show.** The calls were answered with 'body is not allowed'. That is a request-syntax finding and it did not test the missing-Federated-Block behavior. Creating the federated block 10.210.0.0/16 was refused because the exact prefix already had a delegation, which is a setup-order finding.", "",
          "**Plan, with prerequisite separated from syntax.**", "",
          "1. Open Swagger for the versioned IPAM and federation operations in an authenticated session. Record the exact object type, method, parameters and body rules for the candidate list, the create, and the federated block create. If your key cannot read the spec, report that as a gap and stop.",
          "2. Use the clean fixture (`u5`): federated block 10.211.0.0/16 created FIRST, parent B 10.211.1.0/24 inside it, parent A 10.210.1.0/24 with no federated block. The federated block is strictly larger than its parent, so no exact prefix collides.",
          "3. Verify setup order and prerequisites first (steps `u5.supply`, `u5.parent_fed`, `u5.prereq_fed`, `u5.prereq_nofed`). They are client-side read-backs and need no next-available call.",
          "4. Then verify syntax (`u5.na_syntax`): the candidate list on parent B must return candidates. Only then compare parent A (`u5.na_nofed`, observed) and the UI (`ui.s3.na_ui_compare`).",
          "5. Do not call it fixed until the create is read back in an approved lab. Until then the showable path is the manual planning path in Scene 3.", ""]
    L += ["## 7. Fallbacks", "", "| Situation | What to do |", "|---|---|",
          "| Missing tenant data (a provider or fixture is not there) | Name only what is visible. Use the fixture map and the static previews. Do not describe absent data as present. |",
          "| Association still pending | Say it is a rehearsal. Use the labeled offline CIDR comparison or a verified screenshot. Do not reassign a populated source space live. |",
          "| Next available failed or unverified | Skip the branch. Keep the manual planning path. Report the gap. |",
          "| No real leases | Show the configured range, fixed address and reservation. Say live utilization is not staged. Do not generate DHCP traffic. |", ""]
    L += ["## 8. Commands that exist", "", "```bash", "python3 uipam_federation_demo.py probe                                   # read-only",
          "python3 uipam_federation_demo.py run                                     # seed, DRY RUN (the default)",
          "python3 uipam_federation_demo.py run --yes                               # seed, writes DEMO- fixtures, records evidence",
          "python3 uipam_federation_demo.py run --mode verify --run latest          # read-only re-read, updates evidence",
          "python3 uipam_federation_demo.py run --mode report --run latest          # offline operator report",
          "python3 uipam_federation_demo.py run --mode presenter --run latest --attest attest.json   # offline customer script",
          "python3 uipam_federation_demo.py cleanup --run <RUN_ID>                  # shows the plan only",
          "python3 uipam_federation_demo.py cleanup --run <RUN_ID> --yes --approve-cleanup <RUN_ID>", "```", ""]
    return "\n".join(L)

# ---------------------------------------------------------------------------
def cmd_probe():
    G.update(network=True, writes=False, dry=False)
    say("Probe (read-only): checks each collection path and auth.")
    for k, p in EP.items():
        st, resp = http("GET", p, query={"_limit": "1"})
        say(f"  {k:<14} {p:<55} HTTP {st}" + ("" if st < 400 else f" - {msg(resp)}"))
    say("A 404 means the path differs. Check Swagger at " + BASE + "/apidoc")

def parse_chapters():
    wanted = [x.strip().upper() for x in ARGS.chapters.split(",") if x.strip()]
    for c in wanted:
        if c not in CHAPTERS: raise SystemExit(f"unknown chapter {c}")
    return wanted

def cmd_seed():
    global RUN
    wanted = parse_chapters()
    dry = ARGS.dry_run or not ARGS.yes
    G.update(network=True, writes=not dry, dry=dry)
    if not dry and not KEY: raise SystemExit("Set CSP_API_KEY")
    if dry: say("DRY RUN: nothing is sent. Add --yes to write the DEMO- fixtures.")
    RUN = new_run("seed", wanted)
    if any(c not in ("F", "P", "7") for c in wanted): setup()
    for c in wanted:
        CHAPTERS[c]()
    if not dry:
        p = save_evidence(); r = out_path(f"operator_report_{RUN['run_id']}.md"); write_text(r, render_operator(RUN, load_attest()))
        say(f"\nRun id: {RUN['run_id']}\nEvidence: {p}\nOperator report: {r}\nNext: run --mode verify --run {RUN['run_id']}, then --mode presenter --run {RUN['run_id']}")
    else:
        say("\nDry run complete. No evidence was written.")

def load_attest():
    if ARGS and getattr(ARGS, "attest", None):
        return read_json(ARGS.attest)
    return {}

def check_host(run):
    host = urllib.parse.urlparse(BASE).hostname or ""
    if run.get("tenant_host") and host != run["tenant_host"]:
        raise SystemExit(f"this evidence was recorded against {run['tenant_host']}, but CSP_URL points at {host}. Refusing to continue.")

def cmd_verify():
    global RUN
    G.update(network=True, writes=False, dry=False)
    if not KEY: raise SystemExit("Set CSP_API_KEY")
    RUN = load_evidence(ARGS.run); check_host(RUN)
    changed = 0
    for s in RUN["steps"]:
        spec = s.get("spec")
        if not spec: continue
        if spec["kind"] == "assoc": spec = dict(spec, wait=ARGS.readback_wait, interval=ARGS.readback_interval)
        state, note = run_readback(spec); s["readback"] = note
        new = "read-back confirmed" if state == "confirmed" else ("failed" if state == "contradicted" else ("request accepted" if s["status"] in ("read-back confirmed", "request accepted") and state == "unconfirmed" else s["status"]))
        if new != s["status"]: changed += 1; s["status"] = new
        say(f"  {s['sid']:<22} {s['status']:<20} {note}")
    att = load_attest()
    for c in RUN["ui_checks"]: c["verified"] = c["id"] in att.get("ui_verified", [])
    RUN["verified_at"] = now(); p = save_evidence()
    r = out_path(f"operator_report_{RUN['run_id']}.md"); write_text(r, render_operator(RUN, att))
    say(f"\nVerify mode made GET calls only ({len(HTTP_LOG)}). {changed} status change(s). Evidence: {p}  Operator report: {r}")

def load_run_for_offline():
    if ARGS.report:
        with open(ARGS.report, encoding="utf-8") as f: return parse_legacy_report(f.read())
    return load_evidence(ARGS.evidence or ARGS.run)

def cmd_presenter():
    G.update(network=False, writes=False, dry=False)
    run = load_run_for_offline(); att = load_attest()
    text = render_presenter(run, att)
    if ARGS.out == "-": print(text); return
    p = ARGS.out or out_path(f"presenter_script_{run.get('run_id')}.md"); write_text(p, text)
    say(f"Presenter script written to {p}. This mode made no network calls.")

def cmd_report():
    G.update(network=False, writes=False, dry=False)
    run = load_run_for_offline(); att = load_attest()
    text = render_operator(run, att)
    if ARGS.out == "-": print(text); return
    p = ARGS.out or out_path(f"operator_report_{run.get('run_id')}.md"); write_text(p, text)
    say(f"Operator report written to {p}. This mode made no network calls.")

def cmd_cleanup():
    global RUN
    run = load_evidence(ARGS.run); check_host(run)
    plan = [c for c in run["created"] if c.get("run") == run["run_id"] and not c.get("deleted")]
    order = {"range": 0, "fixed": 0, "address": 0, "subnet": 0, "address_block": 0, "ovl_block": 1, "res_block": 1, "fed_block": 2, "ip_space": 3, "realm": 4}
    final = []
    for k in sorted(set(order.values())): final += list(reversed([i for i in plan if order.get(i["kind"], 0) == k]))
    say(f"Cleanup plan for run {run['run_id']} on {run['tenant_host']}: {len(final)} object(s) created by this run.")
    for it in final: say(f"  {it['kind']:<14} {it['name'] or it['id']}")
    if not (ARGS.yes and ARGS.approve_cleanup == run["run_id"]):
        say(f"\nNOT APPROVED. Nothing was deleted. To delete exactly the objects above: --yes --approve-cleanup {run['run_id']}"); return
    if not KEY: raise SystemExit("Set CSP_API_KEY")
    G.update(network=True, writes=True, dry=False)
    for it in final:
        st, o = get_obj(it["id"])
        if st == 404: it["deleted"] = True; say(f"  already gone  {it['name']}"); continue
        if st != 200 or not o or object_label(o) != it["name"] or (o.get("tags") or {}).get("demo") != BASE_TAGS["demo"]:
            say(f"  SKIPPED {it['name']}: it does not look like a demo object, so it will not be touched"); continue
        if it["kind"] == "ip_space": http("PATCH", f"/api/ddi/v1/{it['id']}", {"default_realms": []})
        for attempt in range(3):
            st, resp = http("DELETE", f"/api/ddi/v1/{it['id']}")
            if st < 400 or st == 404: break
            time.sleep(2)
        gone = st < 400 or st == 404; it["deleted"] = gone
        say(f"  delete {it['kind']:<14} {it['name']}: HTTP {st}" + ("" if gone else f" - {msg(resp)}"))
    write_text(out_path(f"evidence_{run['run_id']}.json"), json.dumps(run, indent=1))
    left = [i for i in final if not i.get("deleted")]
    say("  Everything this run created was removed." if not left else f"  {len(left)} object(s) remain. Remove their address blocks first. A stuck delegation may need support.")

def main(argv=None):
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["probe", "run", "cleanup", "unmerge"])
    ap.add_argument("--mode", choices=["seed", "verify", "presenter", "report"], default="seed", help="for run: seed (default), verify, presenter (offline), report (offline)")
    ap.add_argument("--chapters", default="1,2,3,4,5,6,7,8,F", help="seed: comma list from 1-8, F, P")
    ap.add_argument("--dry-run", action="store_true", help="seed: print the plan only (also the default without --yes)")
    ap.add_argument("--yes", action="store_true", help="seed: approve writes of DEMO- fixtures. cleanup: part of the approval")
    ap.add_argument("--approve-cleanup", default="", help="cleanup: type the run id to approve deleting that run's objects")
    ap.add_argument("--run", default="latest", help="run id or 'latest'")
    ap.add_argument("--evidence", default="", help="presenter/report: an evidence JSON file")
    ap.add_argument("--report", default="", help="presenter/report: an older demo_report.md to import")
    ap.add_argument("--attest", default="", help="JSON with ui_verified ids and leases_confirmed")
    ap.add_argument("--attest-template", action="store_true", help="print an attestation template and exit")
    ap.add_argument("--out", default="", help="output file, or - for stdout")
    ap.add_argument("--outdir", default="", help="directory for evidence and reports (default out)")
    ap.add_argument("--next-available", action="store_true", help="seed use case 5: also run the optional operator-only candidate-list and create calls")
    ap.add_argument("--dhcp-host", default="", help="use case 8: NAME of your DHCP host")
    ap.add_argument("--lease-cmd", default="", help="use case 8: your own lease simulator command (opt-in, generates DHCP traffic)")
    ap.add_argument("--prefix-tag", default="", help="name containers DEMO-<tag>-... (the Demo Center passes the deployment short id)")
    ap.add_argument("--projected-filter", default="", help="chapter P: comma list of name fragments")
    ap.add_argument("--attach", default="", help=argparse.SUPPRESS)
    ap.add_argument("--readback-wait", type=float, default=60, help="seconds to wait for an association to complete")
    ap.add_argument("--readback-interval", type=float, default=5)
    ARGS = ap.parse_args(argv)
    configure(); set_prefix(ARGS.prefix_tag or os.environ.get("DEMO_PREFIX_TAG", ""))
    if ARGS.attach: raise SystemExit("--attach was removed. The demo never changes existing customer objects or the displayed integrations.")
    if ARGS.attest_template:
        print(json.dumps({"ui_verified": [], "leases_confirmed": False, "notes": "Add the ids you have actually seen on screen. Ids: " + ", ".join(all_ui_ids())}, indent=1)); return 0
    if ARGS.command == "unmerge": raise SystemExit("unmerge was removed: use case 7 now works on disposable copies and never reassigns a populated space.")
    if ARGS.command == "probe": return cmd_probe()
    if ARGS.command == "cleanup": return cmd_cleanup()
    {"seed": cmd_seed, "verify": cmd_verify, "presenter": cmd_presenter, "report": cmd_report}[ARGS.mode]()
    return 0

if __name__ == "__main__":
    main()
