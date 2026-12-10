"""The Demo Center's pre-resume check (demo_web._reconcile_state), with fake AWS and CSP responses.

Observed live 2026-12-10: a deployment stopped while waiting for Cloud Service IPs. Its endpoint existed but was
missing from the endpoint list, and no AWS resources had been created yet, so Resume was refused as "not fully
verified". Resume must be allowed once the owned endpoint is found by ID through the deployment's own access location
and the AWS side legitimately has nothing yet. A record where nothing was created is resumable (the engine refuses
a new deployment while it is active, and resume never creates a second endpoint)."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

DEP = "demo-20261210-125837-e0f2a8"
EPID = "blkjc6ry656rvqyvnezt73usben6ur3k"
BASE = "https://stage.csp.infoblox.com"


class Resp:
    def __init__(self, body, status=200): self.body = body; self.status_code = status; self.ok = status < 300
    def json(self): return self.body


class Reconcile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "stage"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.cfg = {"infoblox": {"realm": "stage", "base_url": BASE}, "platform": {"aws_region": "eu-north-1"}}

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def run_rec(self, st, endpoints=(), sites=(), by_id=None, cgws=None):
        routes = {"/api/universalinfra/v1/endpoints/": Resp({"results": list(endpoints)}),
                  "/api/universalinfra/v1/accesslocations": Resp({"results": list(sites)})}
        self.got = []
        def get(url, **kw):
            path = url[len(BASE):]; self.got.append(path)
            if path in routes: return routes[path]
            return Resp({"result": by_id}) if by_id is not None else Resp({}, 404)
        ec2 = types.SimpleNamespace(
            describe_customer_gateways=lambda **kw: {"CustomerGateways": [{"CustomerGatewayId": g, "State": "available"} for g in (cgws or [])]})
        with mock.patch.object(self.app.requests, "get", get), \
             mock.patch.dict(sys.modules, {"boto3": types.SimpleNamespace(client=lambda *a, **kw: ec2)}):
            return self.app._reconcile_state({"deployment_id": DEP, "portal_url": BASE, **st}, self.cfg, "key-not-real")

    def ep(self, name=None):
        return {"id": f"infra/endpoint/{EPID}", "name": name or f"Infoblox-Sales-{DEP}-Endpoint", "cnames": ["3.68.12.232", "3.125.54.32"]}

    def site(self, epid=EPID):
        return {"name": f"Infoblox-Sales-{DEP}-SITE", "endpoint_id": epid}

    def test_endpoint_found_through_access_location_and_no_aws_yet_is_verified(self):
        r = self.run_rec({"phase": "planned", "csp_create_posted_at": "2026-12-10T12:58:40Z"}, sites=[self.site()], by_id=self.ep())
        self.assertEqual(r["state"], "verified", r["detail"])
        self.assertIn("No AWS resources created yet", r["detail"]); self.assertIn("through its access location", r["detail"])
        self.assertIn(f"/api/universalinfra/v1/endpoints/{EPID}", self.got)

    def test_listed_endpoint_needs_no_fallback(self):
        r = self.run_rec({"phase": "csp-ready"}, endpoints=[self.ep()])
        self.assertEqual(r["state"], "verified"); self.assertNotIn("/api/universalinfra/v1/accesslocations", self.got)

    def test_customer_gateways_without_vpns_are_verified(self):
        r = self.run_rec({"phase": "csp-ready", "customer_gateway_ids": ["cgw-1", "cgw-2"]}, endpoints=[self.ep()], cgws=["cgw-1", "cgw-2"])
        self.assertEqual(r["state"], "verified"); self.assertIn("2/2 recorded customer gateways", r["detail"])
        r = self.run_rec({"phase": "csp-ready", "customer_gateway_ids": ["cgw-1", "cgw-2"]}, endpoints=[self.ep()], cgws=["cgw-1"])
        self.assertEqual(r["state"], "partial")

    def test_foreign_endpoint_behind_the_site_is_not_accepted(self):
        r = self.run_rec({"phase": "planned", "csp_create_posted_at": "x"}, sites=[self.site()], by_id=self.ep("Someone-Else-Endpoint"))
        self.assertEqual(r["state"], "partial"); self.assertIn("not found", r["detail"])

    def test_conflicting_site_records_are_ambiguous(self):
        r = self.run_rec({"phase": "planned", "csp_create_posted_at": "x"}, sites=[self.site(), self.site("other")])
        self.assertNotEqual(r["state"], "verified"); self.assertIn("ambiguous", r["detail"])

    def test_nothing_created_is_resumable(self):
        # The engine refuses "deploy --new" while this record is active, so the GUI must offer Resume.
        r = self.run_rec({"phase": "planned"})
        self.assertEqual(r["state"], "verified"); self.assertIn("resume retries the create", r["detail"])

    def test_recorded_create_with_endpoint_gone_is_not_verified(self):
        r = self.run_rec({"phase": "planned", "csp_create_posted_at": "x"})
        self.assertEqual(r["state"], "partial"); self.assertIn("not found", r["detail"])

    def test_missing_gateways_and_endpoint_is_stale(self):
        r = self.run_rec({"phase": "aws-vpn-ready", "customer_gateway_ids": ["cgw-1"]}, cgws=[])
        self.assertEqual(r["state"], "stale")


if __name__ == "__main__":
    unittest.main()
