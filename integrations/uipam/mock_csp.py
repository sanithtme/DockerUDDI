#!/usr/bin/env python3
"""
A small local mock of the Universal DDI endpoints the demo uses, for OFFLINE tests of the script and your agent.

IMPORTANT: it encodes what we observed on one tenant plus public client behavior. It is not the real API.
  * duplicate refusal across IP spaces in one realm, same-space refusal, overlapping block declared first
  * a federated block on an exact prefix that already has a delegation is refused
  * next available is a GET that LISTS candidates and takes no body; a POST is not allowed
  * association by PATCH returns 202 and completes after a short delay (MOCK_ASSOC_DELAY seconds, default 1)
  * next available needs a covering federated block unless MOCK_NA_LENIENT=1 (the real API behavior is unknown)
Every request is appended to LOG so tests can prove what was and was not called.

Run:  python3 mock_csp.py 8099
"""
import ipaddress, json, os, sys, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

DB = {"dhcp/host/seed1": {"id": "dhcp/host/seed1", "name": "nios-x-lab", "_k": "dhcp_host"}}
LOG = []
KINDS = {"ipam/ip_space": "ip_space", "ipam/address_block": "address_block", "ipam/subnet": "subnet",
         "federation/federated_realm": "realm", "federation/federated_block": "fed", "federation/overlapping_block": "ovl",
         "federation/reserved_block": "res", "ipam/range": "range", "dhcp/fixed_address": "fixed", "ipam/address": "address", "dhcp/host": "dhcp_host"}

def net(o): return ipaddress.ip_network(f'{o["address"]}/{o["cidr"]}', strict=False)
def of(kind): return [o for o in DB.values() if o["_k"] == kind]
def realms_of(space_id): return set(DB.get(space_id, {}).get("default_realms", []))
def err(status, m): return status, {"error": [{"message": m}]}
def assoc_done(space_id): return time.time() >= DB.get(space_id, {}).get("_assoc_at", 0)

def view(o):
    d = {k: v for k, v in o.items() if not k.startswith("_")}
    if o["_k"] in ("subnet", "address_block"): d["federated_realms"] = sorted(realms_of(o["space"])) if assoc_done(o["space"]) else []
    return d

def check_create(kind, body):
    if kind in ("subnet", "address_block"):
        n = net(body); sp = body["space"]
        for o in of("subnet") + of("address_block"):
            if o["space"] == sp and net(o) == n and o["_k"] == kind:
                return err(400, f"The ipam/{kind}({n[0]} - {n[-1]}) cannot be inserted because it would be contained into ipam/{kind}({n[0]} - {n[-1]}).")
        for r in realms_of(sp):
            for res in [x for x in of("res") if x["federated_realm"] == r]:
                if n.subnet_of(net(res)): return err(400, f"CIDR range '{n}' is inside reserved block '{net(res)}'.")
            if any(n.subnet_of(net(x)) for x in of("ovl") if x["federated_realm"] == r): continue
            for o in of("subnet") + of("address_block"):
                if o["space"] != sp and r in realms_of(o["space"]) and (net(o) == n or (kind == "address_block" and net(o).subnet_of(n))):
                    return err(400, f"CIDR range '{n}' conflicts with existing block `delegation`, '{net(o)}'.")
    if kind in ("ovl", "fed"):
        n = net(body)
        for o in of("subnet") + of("address_block"):
            if body["federated_realm"] in realms_of(o["space"]) and net(o) == n:
                return err(400, f"CIDR range '{n}' conflicts with existing block `delegation`, '{n}'.")
    return None

def candidates(parent_id, cidr, count):
    parent = DB[parent_id]; pn = net(parent); sp = parent["space"]
    if os.environ.get("MOCK_NA_LENIENT") != "1":
        if not [x for x in of("fed") if x["federated_realm"] in realms_of(sp) and pn.subnet_of(net(x))]:
            return err(400, "no Federated block is configured")
    taken = [net(o) for o in of("subnet") + of("address_block") if realms_of(o["space"]) & realms_of(sp) and o["id"] != parent_id]
    out = []
    for cand in pn.subnets(new_prefix=cidr):
        if any(cand.overlaps(t) for t in taken): continue
        out.append({"address": str(cand.network_address), "cidr": cidr, "space": sp}); 
        if len(out) >= count: break
    return 200, {"results": out}

class H(BaseHTTPRequestHandler):
    def _send(self, st, body):
        b = json.dumps(body).encode(); self.send_response(st); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _route(self):
        u = urlparse(self.path); return u.path.replace("/api/ddi/v1/", "").strip("/"), parse_qs(u.query)
    def _body(self):
        n = int(self.headers.get("Content-Length", 0)); return json.loads(self.rfile.read(n)) if n else {}
    def do_GET(self):
        p, q = self._route(); LOG.append(("GET", p))
        if p.endswith("/nextavailableaddressblock"):
            pid = p[: -len("/nextavailableaddressblock")]
            if pid not in DB: return self._send(404, {"error": [{"message": "parent not found"}]})
            st, resp = candidates(pid, int(q["cidr"][0]), int(q.get("count", ["1"])[0])); return self._send(st, resp)
        if p == "federation/delegation":
            rows = [{"address": o["address"], "cidr": o["cidr"], "space": o["space"], "federated_realm": r} for o in of("subnet") + of("address_block") if assoc_done(o["space"]) for r in realms_of(o["space"])]
            f = q.get("_filter", [""])[0]
            return self._send(200, {"results": rows})
        if p in DB:
            o = view(DB[p]); o["utilization"] = {"used": 0, "total": 254}; return self._send(200, {"result": o})
        kind = KINDS.get(p)
        if not kind: return self._send(404, {"error": [{"message": "unknown path"}]})
        res = of(kind); f = q.get("_filter", [""])[0]
        if f.startswith("name=="): res = [o for o in res if o.get("name") == f.split("==")[1].strip('"')]
        if f.startswith("space=="): res = [o for o in res if o.get("space") == f.split("==")[1].strip('"')]
        self._send(200, {"results": [view(o) for o in res]})
    def do_POST(self):
        p, q = self._route(); LOG.append(("POST", p)); body = self._body()
        if p.endswith("/nextavailableaddressblock"): return self._send(405, {"error": [{"message": "method not allowed: use GET to list candidates"}]})
        kind = KINDS.get(p)
        if not kind: return self._send(404, {"error": [{"message": "unknown path"}]})
        if kind in ("realm", "ip_space") and any(o["_k"] == kind and o.get("name") == body.get("name") for o in DB.values()): return self._send(409, {"error": [{"message": "name exists"}]})
        r = check_create(kind, body)
        if r: return self._send(*r)
        oid = f"{p}/{uuid.uuid4()}"; DB[oid] = dict(body, id=oid, _k=kind); self._send(200, {"result": view(DB[oid])})
    def do_PATCH(self):
        p, _ = self._route(); LOG.append(("PATCH", p)); body = self._body()
        if p not in DB: return self._send(404, {"error": [{"message": "not found"}]})
        DB[p].update(body)
        if DB[p]["_k"] == "ip_space" and "default_realms" in body:
            DB[p]["_assoc_at"] = time.time() + float(os.environ.get("MOCK_ASSOC_DELAY", "1")); return self._send(202, {"result": view(DB[p])})
        self._send(200, {"result": view(DB[p])})
    def do_DELETE(self):
        p, _ = self._route(); LOG.append(("DELETE", p))
        if p not in DB: return self._send(404, {"error": [{"message": "not found"}]})
        o = DB[p]
        if o["_k"] == "fed":
            n = net(o)
            if any(realms_of(x["space"]) and o["federated_realm"] in realms_of(x["space"]) and net(x).subnet_of(n) for x in of("subnet") + of("address_block")):
                return self._send(409, {"error": [{"message": "The federated block cannot be deleted because it is referenced by child federated block, reserved block, or delegation."}]})
        del DB[p]; self._send(200, {})
    def log_message(self, *a): pass

def serve(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H); return srv

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    print(f"mock CSP on http://127.0.0.1:{port}"); serve(port).serve_forever()
