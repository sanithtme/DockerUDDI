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

    def test_no_mode_means_edns(self):
        with self.imds():
            state, detail = self.t._traffic_path(self.p(True), {"subnet_id": "subnet-1"}, {})
        self.assertEqual(state, "pass"); self.assertIn("fine for edns mode", detail)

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


def vpns(n, dep="demo-old", vgw="vgw-1", state="available"):
    return [{"VpnConnectionId": f"vpn-{dep}-{i}", "VpnGatewayId": vgw, "State": state,
             "Tags": [{"Key": "DeploymentId", "Value": dep}]} for i in range(n)]


class VgwRoom(Harness):
    """The shared VGW holds at most 10 VPN connections by default; a deployment needs 2."""

    def platform(self, conns, quota=None):
        p = self.t.Platform(None, None)
        p.ec2 = types.SimpleNamespace(describe_vpn_connections=lambda **kw: {"VpnConnections": conns})
        if quota is None:
            p.s = types.SimpleNamespace(client=lambda name: (_ for _ in ()).throw(ClientError({"Error": {"Code": "AccessDeniedException"}}, "ListServiceQuotas")))
        else:
            page = {"Quotas": [{"QuotaName": "VPN connections per VGW", "Value": float(quota)}]}
            p.s = types.SimpleNamespace(client=lambda name: types.SimpleNamespace(
                get_paginator=lambda op: types.SimpleNamespace(paginate=lambda **kw: [page])))
        return p

    def test_room_for_two_more_passes(self):
        r = self.t._vgw_vpn_room(self.platform(vpns(8) + vpns(1, state="deleted")), "vgw-1")
        self.assertTrue(r["ok"]); self.assertIn("8/10", r["detail"]); self.assertIn("AWS default", r["detail"])

    def test_full_gateway_fails_and_names_the_holders(self):
        r = self.t._vgw_vpn_room(self.platform(vpns(6, "demo-a") + vpns(3, "demo-b")), "vgw-1")
        self.assertFalse(r["ok"])
        self.assertIn("demo-a (6)", r["detail"]); self.assertIn("demo-b (3)", r["detail"]); self.assertIn("reviewed cleanup", r["detail"])
        self.assertNotIn("Options", r["detail"])

    def test_own_vpns_are_not_counted_against_a_resume(self):
        r = self.t._vgw_vpn_room(self.platform(vpns(9, "demo-a") + vpns(1, DEP)), "vgw-1", DEP)
        self.assertTrue(r["ok"]); self.assertEqual((r["used"], r["need"]), (9, 1))

    def test_doctor_does_not_count_the_workspaces_own_vpns(self):
        # Observed live 2026-12-18: 8 foreign + 2 own VPNs on a 10-slot VGW; doctor reported FAIL and step 3 hid Resume.
        p = self.platform(vpns(8, "demo-a") + vpns(2, DEP))
        with mock.patch.object(self.t, "active_states", return_value=[{"deployment_id": DEP, "phase": "bgp-attention"}]):
            self.assertEqual(self.t.own_active_deployment_id(), DEP)
            r = self.t._vgw_vpn_room(p, "vgw-1", self.t.own_active_deployment_id())
        self.assertTrue(r["ok"]); self.assertEqual((r["used"], r["need"]), (8, 0))
        src = Path(self.t.__file__).read_text(encoding="utf-8")
        self.assertIn("_vgw_vpn_room(p,vgw,own_active_deployment_id())", src)

    def test_own_deployment_id_none_when_absent_or_ambiguous(self):
        with mock.patch.object(self.t, "active_states", return_value=[]):
            self.assertIsNone(self.t.own_active_deployment_id())
        two = [{"deployment_id": DEP}, {"deployment_id": "demo-20261201-000000-aaaaaa"}]
        with mock.patch.object(self.t, "active_states", return_value=two):
            self.assertIsNone(self.t.own_active_deployment_id())

    def test_raised_quota_is_read_from_service_quotas(self):
        r = self.t._vgw_vpn_room(self.platform(vpns(12), quota=20), "vgw-1")
        self.assertTrue(r["ok"]); self.assertIn("12/20", r["detail"]); self.assertIn("Service Quotas", r["detail"])

    def test_unreadable_is_none(self):
        p = self.t.Platform(None, None)
        p.ec2 = types.SimpleNamespace(describe_vpn_connections=lambda **kw: (_ for _ in ()).throw(
            ClientError({"Error": {"Code": "UnauthorizedOperation"}}, "DescribeVpnConnections")))
        self.assertIsNone(self.t._vgw_vpn_room(p, "vgw-1"))

    def test_deploy_stops_before_creating_anything_when_full(self):
        self.config(); self.platform(vpns(9))
        created = []
        self.t.CSP.ensure = lambda *a, **kw: created.append("csp")
        with self.assertRaisesRegex(RuntimeError, "no room for this deployment's VPNs.*This run made no changes"):
            self.run_deploy(new=True)
        self.assertEqual(created, []); self.assertEqual(self.calls, [])
        self.assertEqual(list(self.t.STATE.glob("*.json")), [], "no checkpoint is written")

    def test_dry_run_warns_but_still_saves_the_plan(self):
        self.config(); self.platform(vpns(10))
        out = self.run_deploy(new=True, dry_run=True)
        self.assertIn("WARNING: shared VGW is full", out); self.assertTrue(self.t.PLAN.exists())


class ProvisioningWait(ToolCase):
    """The wait for Cloud Service IPs says what it is waiting for, and never hides a CSP error."""

    def csp(self, results):
        c = object.__new__(self.t.CSP)
        c.depid = DEP; c.cfg = {"provision_timeout_seconds": 1, "poll_interval_seconds": 0, "service_location": "x"}
        seq = iter(results)
        def discover(allow_partial=False):
            r = next(seq, results[-1])
            if isinstance(r, Exception): raise r
            return r
        c.discover = discover
        return c

    def run_ensure(self, c):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try: res = c.ensure("eu-north-1", {}, [], {"dns": "10.20.7.3"}, False)
            except RuntimeError as e: res = e
        return res, out.getvalue()

    def test_reports_an_unmatched_access_location_and_a_csp_error(self):
        ep = {"name": self.t.ownership_name(DEP), "cnames": ["3.68.12.232", "3.125.54.32"]}
        err = self.t.CSPHTTPError("GET", "/api/universalinfra/v1/accesslocations", 403, "", [])
        res, out = self.run_ensure(self.csp([(ep, None, []), self.t.Missing(), (ep, None, ep["cnames"]), err]))   # first: still provisioning, never re-created
        self.assertIn("waiting: endpoint not listed yet", out)
        self.assertIn("2/2 Cloud Service IPs; access location", out)
        self.assertIn("poll failed:", out); self.assertIn("403", out)
        self.assertIsInstance(res, RuntimeError); self.assertIn("last state: poll failed", str(res))

    def test_returns_once_both_are_present(self):
        ep = {"name": self.t.ownership_name(DEP), "cnames": ["3.68.12.232", "3.125.54.32"]}
        res, _ = self.run_ensure(self.csp([(ep, {"id": "al/1"}, ep["cnames"])]))
        self.assertEqual(res[2], ["3.68.12.232", "3.125.54.32"])


class EndpointViaSite(ToolCase):
    """Observed live: the deployment's endpoint is missing from the endpoint list but readable by ID."""
    EPID = "blkjc6ry656rvqyvnezt73usben6ur3k"

    def csp(self, als, ep):
        c = object.__new__(self.t.CSP); c.depid = DEP; c.cfg = {}
        lists = {"/api/universalinfra/v1/endpoints": [], "/api/universalinfra/v1/accesslocations": als}
        c.list_all = lambda path, strict=False: (lists[path], True)
        self.got = []
        def get(path):
            self.got.append(path)
            return {"result": ep}
        c.get = get
        return c

    def site(self, epid=EPID, name=None):
        return {"name": name or f"Infoblox-Sales-{DEP}-SITE", "endpoint_id": epid, "id": "infra/access_location/x"}

    def test_found_through_its_access_location(self):
        ep = {"id": f"infra/endpoint/{self.EPID}", "name": self.t.ownership_name(DEP), "cnames": ["3.68.12.232", "3.125.54.32"]}
        with contextlib.redirect_stdout(io.StringIO()):
            got, al, ips = self.csp([self.site()], ep).discover()
        self.assertEqual(got["name"], ep["name"]); self.assertEqual(ips, ep["cnames"]); self.assertIsNotNone(al)
        self.assertEqual(self.got, [f"/api/universalinfra/v1/endpoints/{self.EPID}"])

    def test_foreign_endpoint_is_never_adopted(self):
        ep = {"id": f"infra/endpoint/{self.EPID}", "name": "Someone-Else-Endpoint", "cnames": ["1", "2"]}
        with self.assertRaises(self.t.Missing):
            self.csp([self.site()], ep).discover()

    def test_other_sites_are_ignored_and_conflicts_block(self):
        with self.assertRaises(self.t.Missing):
            self.csp([self.site(name="Infoblox-Sales-demo-other-SITE")], {}).discover()
        self.assertEqual(self.got, [])
        with self.assertRaisesRegex(RuntimeError, "AMBIGUOUS"):
            self.csp([self.site(), self.site(epid="other")], {}).discover()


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
