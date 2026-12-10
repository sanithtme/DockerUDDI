"""Traffic execution modes (no AWS, CSP or network calls).

controller_container (default): every traffic operation and the READY DNS check run from the runtime on the shared
controller, so deploy launches no EC2 instance. dedicated_client: deploy also launches one client EC2 per deployment.
A recorded deployment keeps the mode it was created with; a legacy record with a client is dedicated_client.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import types
import unittest
from pathlib import Path
from unittest import mock

import yaml
from botocore.exceptions import ClientError

from test_deployment_lifecycle import ToolCase, args

ROOT = Path(__file__).resolve().parents[1]
DEP = "demo-20261210-100000-abc123"
CFG = ("platform: {aws_region: eu-north-1%s}\n"
       "infoblox: {realm: stage, service_location: 'AWS US East (N. Virginia)', provision_timeout_seconds: 0}\n"
       "vpn: {}\nservices: {}\n")


class Harness(ToolCase):
    """Runs deploy() end to end against fakes and records which AWS steps ran."""

    def setUp(self):
        super().setUp()
        os.environ.pop("INFOBLOX_DEMO_ADMIN_BOOTSTRAP", None)
        self.calls = []
        calls = self.calls

        class FakeAWS:
            def __init__(self, p, vpn, env): pass
            def vgw(self, dry): return "vgw-1"
            def cgw(self, ip, depid, dry): calls.append("cgw"); return f"cgw-{ip}"
            def vpn(self, g, vgw, cidr, key, depid, i, dry): calls.append("vpn"); return f"vpn-{i}"
            def outside(self, v, cidr): return "198.51.100.1"
            def propagate(self, vgw, dry): calls.append("propagate-dry" if dry else "propagate")
            def client(self, depid, dns, dry=False): calls.append("client-dry" if dry else "client"); return "<new-client>" if dry else "i-client1"

        class FakeCSP:
            def __init__(self, *a, **kw): pass
            def discover(self, **kw): return ({"id": "ep/1", "name": "x"}, {"id": "al/1"}, ["3.3.3.3", "4.4.4.4"])
            def ensure(self, region, vpn, keys, svc, dry, on_created=None):
                ep = {"id": "ep/1", "service_ip": svc["dns"], "name": "ep", "universal_service_id": "us/1"}
                return ep, {"id": "al/1"}, ["3.3.3.3", "4.4.4.4"], True
            def update(self, *a, **kw): calls.append("csp-update")

        p = types.SimpleNamespace(region="eu-north-1",
                                  shared=lambda dry=False: {"vpc_id": "vpc-1", "subnet_id": "subnet-1", "route_table_ids": ["rtb-1"]},
                                  used_service_networks=lambda: set(), used_tunnel_cidrs=lambda: set(),
                                  revalidate_plan=lambda *a: None,
                                  reserve_service=lambda depid, dry=False, planned=None: planned or {"cidr": "10.20.9.0/24", "dns": "10.20.9.3", "neighbours": ["10.20.9.4", "10.20.9.5"]},
                                  reserve_tunnel_cidrs=lambda depid, planned=None: planned or ["169.254.40.0/30", "169.254.41.0/30"])
        self.t.Platform = lambda cfg, vpn: p
        self.t.AWS = FakeAWS
        self.t.CSP = FakeCSP
        self.t.demo_allocator.get = lambda: None
        self.t._verify_connectivity = lambda depid, st, aw, vp, outs, vgw, c: self.t._checkpoint(depid, "ready", st)

    def config(self, mode=None):
        Path("config.yaml").write_text(CFG % (f", traffic_execution: {mode}" if mode else ""))

    def run_deploy(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.t.deploy(args(**kw))
        return out.getvalue()

    def saved(self, depid=DEP):
        return json.loads(self.t.spath(depid).read_text())


class Modes(Harness):
    def test_default_mode_launches_no_client(self):
        self.config()
        out = self.run_deploy(new=True)
        depid = [l.split()[-1] for l in out.splitlines() if l.startswith("Deployment ID:")][0]
        st = self.saved(depid)
        self.assertNotIn("client", self.calls, "controller_container must not launch an EC2 instance")
        self.assertIn("propagate", self.calls, "route propagation is still required")
        self.assertEqual(st["phase"], "ready"); self.assertEqual(st["traffic_execution"], "controller_container")
        self.assertNotIn("client_instance_id", st)
        self.assertIn("traffic=this runtime", out)

    def test_dedicated_client_mode_still_launches_one(self):
        self.config("dedicated_client")
        out = self.run_deploy(new=True)
        depid = [l.split()[-1] for l in out.splitlines() if l.startswith("Deployment ID:")][0]
        st = self.saved(depid)
        self.assertEqual(self.calls.count("client"), 1)
        self.assertEqual(st["client_instance_id"], "i-client1"); self.assertEqual(st["traffic_execution"], "dedicated_client")

    def test_dry_run_plan_records_the_mode_and_plans_no_client(self):
        self.config()
        out = self.run_deploy(new=True, dry_run=True)
        plan = json.loads(self.t.PLAN.read_text())
        self.assertEqual(plan["traffic_execution"], "controller_container")
        self.assertNotIn("client-dry", self.calls); self.assertIn("traffic from this runtime (no client EC2)", out)

    def _resume_state(self, **kw):
        self.t.save(DEP, {"deployment_id": DEP, "phase": "aws-vpn-ready", "portal_url": "https://stage.csp.infoblox.com",
                          "service_location": "AWS US East (N. Virginia)", "csp_created": True,
                          "service_network": {"cidr": "10.20.9.0/24", "dns": "10.20.9.3", "neighbours": ["10.20.9.4", "10.20.9.5"]},
                          "tunnel_inside_cidrs": ["169.254.40.0/30", "169.254.41.0/30"], **kw})
        self.t.load_psks = lambda depid, vpn, dry: ["psk-one-not-real", "psk-two-not-real"]
        self.t.kpath = lambda depid: Path(".")          # resume: the persisted PSK file "exists" (placeholder values only)

    def test_legacy_record_with_a_client_keeps_dedicated_mode(self):
        self.config()                                       # config says controller_container
        self._resume_state(client_instance_id="i-legacy")
        self.run_deploy()
        self.assertIn("client", self.calls)
        self.assertEqual(self.saved()["traffic_execution"], "dedicated_client")

    def test_recorded_mode_wins_over_a_changed_config(self):
        self.config("dedicated_client")
        self._resume_state(traffic_execution="controller_container")
        out = self.run_deploy()
        self.assertNotIn("client", self.calls)
        self.assertIn("keeps that mode", out)

    def test_interrupted_deployment_without_a_mode_takes_the_default(self):
        # e.g. stopped at the VPN step before this change: no client yet, so it continues without one
        self.config()
        self._resume_state()
        self.run_deploy()
        self.assertNotIn("client", self.calls)
        self.assertEqual(self.saved()["traffic_execution"], "controller_container")

    def test_unknown_mode_is_rejected(self):
        self.config("laptop")
        with self.assertRaisesRegex(RuntimeError, "platform.traffic_execution must be one of"):
            self.run_deploy(new=True, dry_run=True)

    def test_status_names_the_traffic_source(self):
        self._resume_state(traffic_execution="controller_container")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.t.status(types.SimpleNamespace(deployment_id=None))
        text = out.getvalue()
        self.assertIn("Route propagation", text); self.assertNotIn("Demo client", text)
        self.assertIn("from this runtime on the controller (no client EC2)", text)


class TrafficPath(ToolCase):
    def p(self, value=None, error=None):
        def attr(**kw):
            if error: raise ClientError({"Error": {"Code": error, "Message": error}}, "DescribeInstanceAttribute")
            return {"SourceDestCheck": {"Value": value}}
        return types.SimpleNamespace(ec2=types.SimpleNamespace(describe_instance_attribute=attr))

    def imds(self, subnet="subnet-1"):
        vals = {"instance-id": "i-ctrl", "mac": "0a:00:00:00:00:01", "network/interfaces/macs/0a:00:00:00:00:01/subnet-id": subnet}
        return mock.patch.object(self.t, "_imds", lambda path, timeout=1.0: vals.get(path))

    def test_spoof_mode_fails_while_the_check_is_on(self):
        with self.imds():
            state, detail = self.t._traffic_path(self.p(True), {"subnet_id": "subnet-1"}, {"telemetry_integration": {"dns_source_mode": "spoof"}})
        self.assertEqual(state, "fail"); self.assertIn("dropped by AWS", detail)

    def test_edns_mode_passes_and_explains(self):
        with self.imds():
            state, detail = self.t._traffic_path(self.p(True), {"subnet_id": "subnet-1"}, {"telemetry_integration": {"dns_source_mode": "edns"}})
        self.assertEqual(state, "pass"); self.assertIn("shared subnet subnet-1", detail)

    def test_other_subnet_or_unreadable_attribute_is_unverified(self):
        with self.imds("subnet-other"):
            self.assertEqual(self.t._traffic_path(self.p(False), {"subnet_id": "subnet-1"}, {})[0], "unverified")
        with self.imds():
            state, detail = self.t._traffic_path(self.p(error="UnauthorizedOperation"), {"subnet_id": "subnet-1"}, {})
        self.assertEqual(state, "unverified"); self.assertIn("ec2:DescribeInstanceAttribute", detail)

    def test_off_ec2_is_unverified(self):
        with mock.patch.object(self.t, "_imds", lambda path, timeout=1.0: None):
            self.assertEqual(self.t._traffic_path(self.p(True), {"subnet_id": "subnet-1"}, {})[0], "unverified")


class Defaults(unittest.TestCase):
    def test_template_defaults(self):
        cfg = yaml.safe_load((ROOT / "config" / "unified.example.yaml").read_text())
        self.assertEqual(cfg["platform"]["traffic_execution"], "controller_container")
        self.assertEqual(cfg["telemetry_integration"]["dns_source_mode"], "edns")
        self.assertEqual(yaml.safe_load((ROOT / "config" / "config.example.yaml").read_text())["dns"]["source_mode"], "edns")

    def test_iam_example_marks_client_permissions_optional(self):
        text = (ROOT / "docs" / "iam" / "controller-role-policy.example.json").read_text()
        self.assertIn("ec2:DescribeInstanceAttribute", text)


if __name__ == "__main__":
    unittest.main()
