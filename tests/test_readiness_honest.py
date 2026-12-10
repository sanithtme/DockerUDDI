"""Readiness reports PASS, FAIL or UNVERIFIED honestly, and only a FAIL blocks deployment (no network, AWS or CSP calls).

Also covers the engine's per-check doctor helpers, the service location recorded with a deployment, and the verified
migration of legacy records that have no realm (UNKNOWN REALM)."""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import requests

TOOL = Path(__file__).resolve().parents[1] / "backend" / "deployment" / "demo_tool.py"
try:
    import fcntl  # noqa: F401
    from botocore.exceptions import ClientError
    HAVE_ENGINE = True
except ImportError:  # pragma: no cover
    HAVE_ENGINE = False


class Probe(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")

    def probe(self, status=None, exc=None, required=True):
        r = types.SimpleNamespace(status_code=status, ok=status is not None and 200 <= status < 300)
        with mock.patch.object(self.app.requests, "request", side_effect=exc) if exc else mock.patch.object(self.app.requests, "request", return_value=r):
            return self.app._probe("GET", "https://stage.csp.infoblox.com", "/x", "k", required=required)[:2]

    def test_status_mapping(self):
        self.assertEqual(self.probe(200)[0], "pass"); self.assertIn("API access confirmed", self.probe(200)[1])
        self.assertEqual(self.probe(401)[0], "fail")
        self.assertEqual(self.probe(403)[0], "fail")
        self.assertIn("not proof of a missing licence", self.probe(403)[1])
        self.assertEqual(self.probe(403, required=False)[0], "unverified")
        self.assertEqual(self.probe(404)[0], "unverified")
        self.assertEqual(self.probe(503)[0], "unverified")
        self.assertEqual(self.probe(302)[0], "fail")
        self.assertEqual(self.probe(exc=requests.exceptions.SSLError("bad cert"))[0], "fail")
        self.assertEqual(self.probe(exc=requests.exceptions.ConnectTimeout("slow"))[0], "unverified")


class Readiness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        (ws / "config.yaml").write_text("infoblox: {realm: stage, base_url: 'https://stage.csp.infoblox.com', service_location: 'AWS US East (N. Virginia)'}\n"
                                        "services: {dns_enabled: false, dhcp_enabled: true, threat_defense_enabled: true}\n")
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "stage"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.app._session_api_key = "test-key-not-real"

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def run_with(self, auth=("pass", "ok", 200), doctor=None, transport=None):
        doctor = doctor if doctor is not None else [{"name": "AWS identity", "state": "pass", "detail": "acct", "scope": "deployment"},
                                                    {"name": "VPN and customer gateway quotas", "state": "unverified", "detail": "no permission", "scope": "deployment"}]
        out = "✓ AWS identity\nDOCTOR-JSON " + json.dumps({"checks": doctor})
        probes = lambda method, base, path, key, **kw: auth if "universalinfra" in path else ("pass", "API access confirmed (HTTP 200)", 200)
        with mock.patch.object(self.app, "_probe", probes), \
             mock.patch.object(self.app, "_portal_transport", lambda base: transport or [("Portal DNS resolution", "pass", "ok"), ("Portal HTTPS and TLS", "pass", "ok")]), \
             mock.patch.object(self.app, "_controller_capacity", lambda: [("Controller disk", "pass", "ok"), ("Controller memory", "pass", "ok")]), \
             mock.patch.object(self.app.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0 if all(d["state"] != "fail" for d in doctor) else 1, out, "")), \
             mock.patch.object(self.app, "_reconcile_state", lambda *a: {"state": "none", "verified": True}):
            r = self.app.run_readiness()
        return r, {c["name"]: c for c in r["checks"]}

    def test_unverified_is_shown_but_does_not_block(self):
        r, c = self.run_with()
        self.assertTrue(r["deployment_ready"])
        self.assertEqual(c["Licences and entitlements"]["state"], "unverified")
        self.assertEqual(c["VPN and customer gateway quotas"]["state"], "unverified")
        self.assertEqual(c["NIOS-XaaS API access"]["state"], "pass")

    def test_the_nios_check_is_not_a_second_auth_request_called_licence(self):
        r, c = self.run_with()
        self.assertNotIn("NIOS-XaaS", c)                                        # old duplicate card is gone
        self.assertIn("not verifiable", c["Licences and entitlements"]["detail"].lower())

    def test_disabled_service_is_skipped_not_blocking(self):
        r, c = self.run_with()
        self.assertEqual((c["DNS API access"]["state"], c["DNS API access"]["scope"]), ("skipped", "info"))
        self.assertEqual(c["DHCP / IPAM API access"]["state"], "pass")

    def test_a_doctor_failure_blocks(self):
        r, c = self.run_with(doctor=[{"name": "Shared VGW attached to the VPC", "state": "fail", "detail": "none", "scope": "deployment"}])
        self.assertFalse(r["deployment_ready"]); self.assertEqual(c["Shared VGW attached to the VPC"]["ok"], False)

    def test_403_means_authenticated_but_no_nios_access(self):
        r, c = self.run_with(auth=("fail", "HTTP 403: access denied", 403))
        self.assertEqual((c["Infoblox authentication"]["state"], c["NIOS-XaaS API access"]["state"]), ("pass", "fail"))
        self.assertFalse(r["deployment_ready"])

    def test_rejected_key_blocks(self):
        r, c = self.run_with(auth=("fail", "HTTP 401: API key rejected", 401))
        self.assertEqual(c["Infoblox authentication"]["state"], "fail"); self.assertFalse(r["deployment_ready"])

    def test_tls_failure_is_its_own_check_and_blocks(self):
        r, c = self.run_with(transport=[("Portal DNS resolution", "pass", "ok"), ("Portal HTTPS and TLS", "fail", "TLS certificate verification failed")])
        self.assertEqual(c["Portal HTTPS and TLS"]["state"], "fail"); self.assertFalse(r["deployment_ready"])

    def test_engine_without_structured_output_is_one_card(self):
        out = self.app._doctor_checks("Traceback: boom", 2)
        self.assertEqual((out[0]["name"], out[0]["state"]), ("AWS deployment access", "fail"))


@unittest.skipUnless(HAVE_ENGINE, "demo_tool requires fcntl/botocore (Linux runtime)")
class Engine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.cwd = os.getcwd(); os.chdir(self.tmp.name)
        os.environ["INFOBLOX_API_KEY"] = "test-key-not-real"
        spec = importlib.util.spec_from_file_location("demo_tool_readiness", TOOL)
        self.t = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.t)

    def tearDown(self):
        os.chdir(self.cwd); self.tmp.cleanup(); os.environ.pop("INFOBLOX_DEMO_REALM", None)

    def err(self, code):
        return ClientError({"Error": {"Code": code, "Message": code}}, "op")

    def test_dry_run_mapping(self):
        def raise_(code):
            def f(**kw): raise self.err(code)
            return f
        self.assertEqual(self.t._dry_run(raise_("DryRunOperation"))[0], "pass")
        self.assertEqual(self.t._dry_run(raise_("UnauthorizedOperation"))[0], "fail")
        self.assertEqual(self.t._dry_run(raise_("InvalidParameterValue"))[0], "unverified")

    def test_csp_error_mapping(self):
        e = lambda s: self.t.CSPHTTPError("GET", "/x", s)
        self.assertEqual(self.t._csp_state(e(401))[0], "fail")
        self.assertEqual(self.t._csp_state(e(403))[0], "fail")
        self.assertEqual(self.t._csp_state(e(403), required=False)[0], "unverified")
        self.assertEqual(self.t._csp_state(e(500))[0], "unverified")

    def test_vpn_quotas(self):
        quotas = [{"QuotaName": "VPN connections per Region", "Value": 50.0}, {"QuotaName": "Customer gateways per Region", "Value": 50.0}]
        pag = types.SimpleNamespace(paginate=lambda **kw: [{"Quotas": quotas if kw["ServiceCode"] == "ec2" else []}])
        p = types.SimpleNamespace(s=types.SimpleNamespace(client=lambda n: types.SimpleNamespace(get_paginator=lambda n: pag)),
                                  ec2=types.SimpleNamespace(describe_vpn_connections=lambda: {"VpnConnections": [{"State": "available"}] * 49},
                                                            describe_customer_gateways=lambda: {"CustomerGateways": []}))
        state, detail = self.t._vpn_quotas(p)
        self.assertEqual(state, "fail"); self.assertIn("VPN connections 49/50", detail)
        denied = types.SimpleNamespace(s=types.SimpleNamespace(client=lambda n: (_ for _ in ()).throw(self.err("AccessDeniedException"))))
        self.assertEqual(self.t._vpn_quotas(denied)[0], "unverified")

    CFG = "platform: {aws_region: eu-north-1}\ninfoblox: {realm: stage, service_location: '%s'}\nvpn: {}\nservices: {}\n"

    def test_resume_refuses_a_changed_service_location(self):
        Path("config.yaml").write_text(self.CFG % "AWS US East (N. Virginia)")
        self.t.save("demo-1", {"deployment_id": "demo-1", "phase": "bgp-attention", "portal_url": "https://stage.csp.infoblox.com",
                               "service_location": "AWS US West (Oregon)"})
        self.t.Platform = lambda *a: self.fail("no AWS call on a location mismatch")
        with self.assertRaisesRegex(RuntimeError, "Service location mismatch: demo-1 was created at 'AWS US West \\(Oregon\\)'"):
            self.t.deploy(types.SimpleNamespace(new=False, deployment_id=None, dry_run=False, config="config.yaml"))

    def test_untouched_deployment_may_take_a_new_location(self):
        # The portal refused the first CREATE (HTTP 400): still 'planned', nothing created, so the location may change.
        Path("config.yaml").write_text(self.CFG % "AWS US East (N. Virginia)")
        self.t.save("demo-1", {"deployment_id": "demo-1", "phase": "planned", "portal_url": "https://stage.csp.infoblox.com",
                               "service_location": "AWS Europe (Frankfurt)", "service_network": {"cidr": "10.20.5.0/24"}})
        class Reached(Exception): pass
        def platform(*a): raise Reached()
        self.t.Platform = platform
        with self.assertRaises(Reached):        # got past the location check to the AWS step
            self.t.deploy(types.SimpleNamespace(new=False, deployment_id=None, dry_run=False, config="config.yaml"))

    def test_location_stays_fixed_once_anything_may_exist(self):
        Path("config.yaml").write_text(self.CFG % "AWS US East (N. Virginia)")
        for extra in ({"csp_create_posted_at": "2026-12-10T09:00:06Z"}, {"customer_gateway_ids": ["cgw-1"]}, {"phase": "csp-ready"}):
            st = {"deployment_id": "demo-1", "phase": "planned", "portal_url": "https://stage.csp.infoblox.com",
                  "service_location": "AWS Europe (Frankfurt)"}; st.update(extra)
            self.t.save("demo-1", st)
            self.t.Platform = lambda *a: self.fail("no AWS call on a location mismatch")
            with self.assertRaisesRegex(RuntimeError, "Service location mismatch"):
                self.t.deploy(types.SimpleNamespace(new=False, deployment_id=None, dry_run=False, config="config.yaml"))

    def test_new_deployment_needs_a_listed_location(self):
        Path("config.yaml").write_text(self.CFG % "AWS Europe (Frankfurt)")         # Stage refused Frankfurt
        self.t.Platform = lambda *a: self.fail("no AWS call for an unlisted location")
        with self.assertRaisesRegex(RuntimeError, "not in the administrator's list"):
            self.t.deploy(types.SimpleNamespace(new=True, deployment_id=None, dry_run=True, config="config.yaml"))

    def migrate(self, state, owned):
        Path("config.yaml").write_text(self.CFG % "AWS US East (N. Virginia)")
        self.t.save("demo-old", {"deployment_id": "demo-old", **state})
        self.t.CSP = lambda cfg, depid: types.SimpleNamespace(owned_endpoint=lambda: owned)
        self.t.migrate_realm(types.SimpleNamespace(config="config.yaml", deployment_id="demo-old"))
        return self.t._load_state("demo-old")

    def test_migrate_realm_records_the_portal_only_with_evidence(self):
        st = self.migrate({"phase": "bgp-attention", "csp_created": True}, ({"name": "Infoblox-Sales-demo-old-Endpoint"}, True))
        self.assertEqual(st["portal_url"], "https://stage.csp.infoblox.com"); self.assertIn("listed by", st["realm_migration_evidence"])
        with self.assertRaisesRegex(RuntimeError, "may belong to another realm"):
            self.migrate({"phase": "ready", "csp_created": True}, (None, True))
        self.assertNotIn("portal_url", self.t._load_state("demo-old"))
        st = self.migrate({"phase": "planned"}, (None, True))                     # nothing was ever created in the CSP
        self.assertIn("no NIOS-XaaS resources", st["realm_migration_evidence"])


if __name__ == "__main__":
    unittest.main()
