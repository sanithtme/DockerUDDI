"""Regression tests for backend/deployment/demo_tool.py lifecycle safety (no AWS or CSP calls are made).

Covers: deployment selection (saved plan vs active deployment, --new, explicit/cleaned IDs), exact CSP endpoint /
access-location discovery, explicit security-policy selection, tunnel mapping by name, BGP telemetry matched by
outside IP, verified AWS cleanup that never claims success on failure, and the deployment lock.
"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import types
import unittest
from unittest import mock
from pathlib import Path

try:
    import fcntl  # noqa: F401  (demo_tool needs it; it is Linux-only like the runtime)
    from botocore.exceptions import ClientError
    HAVE_DEPS = True
except ImportError:  # pragma: no cover - Windows dev machines
    HAVE_DEPS = False

TOOL = Path(__file__).resolve().parents[1] / "backend" / "deployment" / "demo_tool.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("demo_tool_under_test", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def args(**kw):
    base = dict(new=False, deployment_id=None, dry_run=False, config="config.yaml")
    base.update(kw)
    return types.SimpleNamespace(**base)


def aws_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


@unittest.skipUnless(HAVE_DEPS, "demo_tool requires fcntl/botocore (Linux runtime)")
class ToolCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        os.environ["INFOBLOX_API_KEY"] = "test-key-not-real"
        self.t = load_tool()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def state(self, depid, phase, **kw):
        self.t.save(depid, {"deployment_id": depid, "phase": phase, **kw})

    def plan(self, depid):
        self.t.PLAN.write_text(json.dumps({"deployment_id": depid, "service_network": {"cidr": "10.20.9.0/24"},
                                           "tunnel_inside_cidrs": ["169.254.40.0/30", "169.254.41.0/30"]}))


class Selection(ToolCase):
    def test_active_deployment_wins_over_stale_plan(self):
        self.state("demo-active", "bgp-attention")
        self.plan("demo-stale-plan")
        depid, plan, is_new = self.t._select_deployment(args())
        self.assertEqual((depid, plan, is_new), ("demo-active", None, False))

    def test_plain_deploy_executes_saved_plan_as_new_when_nothing_active(self):
        self.plan("demo-planned")
        depid, plan, is_new = self.t._select_deployment(args())
        self.assertEqual(depid, "demo-planned")
        self.assertTrue(is_new)
        self.assertEqual(plan["service_network"]["cidr"], "10.20.9.0/24")

    def test_new_refused_while_a_deployment_is_active(self):
        self.state("demo-active", "csp-ready")
        with self.assertRaisesRegex(RuntimeError, "already active"):
            self.t._select_deployment(args(new=True))
        with self.assertRaisesRegex(RuntimeError, "already active"):
            self.t._select_deployment(args(new=True, dry_run=True))

    def test_new_ignores_saved_plan_and_allows_after_cleanup(self):
        self.state("demo-old", "cleaned")
        self.state("demo-csp-left", "aws-cleaned")
        self.plan("demo-planned")
        depid, plan, is_new = self.t._select_deployment(args(new=True))
        self.assertNotIn(depid, ("demo-planned", "demo-old", "demo-csp-left"))
        self.assertIsNone(plan)
        self.assertTrue(is_new)

    def test_explicit_ids_are_scoped_and_cleaned_ids_refused(self):
        self.state("demo-done", "cleaned")
        self.state("demo-half", "aws-cleaned")
        for depid in ("demo-done", "demo-half"):
            with self.assertRaisesRegex(RuntimeError, "cannot be resumed"):
                self.t._select_deployment(args(deployment_id=depid))
        with self.assertRaisesRegex(RuntimeError, "not recorded"):
            self.t._select_deployment(args(deployment_id="demo-somebody-else"))

    def test_multiple_active_requires_explicit_choice(self):
        self.state("demo-a", "ready")
        self.state("demo-b", "planned")
        with self.assertRaisesRegex(RuntimeError, "Multiple active"):
            self.t._select_deployment(args())
        self.assertEqual(self.t._select_deployment(args(deployment_id="demo-b"))[0], "demo-b")

    def test_unreadable_state_is_not_guessed(self):
        self.t.STATE.mkdir()
        self.t.spath("demo-broken").write_text("{not json")
        with self.assertRaisesRegex(RuntimeError, "unreadable"):
            self.t._select_deployment(args(deployment_id="demo-broken"))

    def test_reserved_states_keep_networks_of_aws_cleaned(self):
        self.state("demo-half", "aws-cleaned", service_network={"cidr": "10.20.5.0/24"})
        self.state("demo-done", "cleaned", service_network={"cidr": "10.20.6.0/24"})
        self.assertEqual([x["deployment_id"] for x in self.t.active_states()], [])
        self.assertEqual([x["deployment_id"] for x in self.t.reserved_states()], ["demo-half"])

    def test_checkpoint_writes_are_atomic_and_private(self):
        self.t._checkpoint("demo-x", "planned", None, region="eu-north-1")
        p = self.t.spath("demo-x")
        self.assertEqual(json.loads(p.read_text())["phase"], "planned")
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual([x.name for x in self.t.STATE.iterdir() if x.name.endswith(".tmp")], [])


class FakeCSP:
    """Patch CSP.get with canned responses keyed by path prefix."""
    def __init__(self, t, depid, responses):
        self.csp = t.CSP({"realm": "stage", "base_url": "https://stage.csp.infoblox.com"}, depid)
        self.posts = []
        self.csp.get = lambda path: next(v for k, v in responses.items() if path.startswith(k))
        self.csp.post = lambda path, body: self.posts.append((path, body)) or {}


class Discovery(ToolCase):
    DEP = "demo-20261204-101500-a1b2c3"

    def ep(self, depid, **kw):
        return {"id": f"universalinfra/endpoint/{depid}-id", "name": self.t.ownership_name(depid),
                "cnames": ["3.3.3.3", "4.4.4.4"], **kw}

    def test_owned_endpoint_selected_among_unrelated(self):
        f = FakeCSP(self.t, self.DEP, {
            "/api/universalinfra/v1/endpoints/": {"results": [self.ep("demo-other-1"), self.ep(self.DEP), self.ep("demo-other-2")]},
            "/api/universalinfra/v1/accesslocations": {"results": [
                {"id": "al-other", "name": "Infoblox-Sales-demo-other-1-SITE", "endpoint_id": "x"},
                {"id": "al-mine", "name": "something", "endpoint_id": f"{self.DEP}-id"}]}})
        ep, al, ips = f.csp.discover()
        self.assertEqual(ep["name"], self.t.ownership_name(self.DEP))
        self.assertEqual(al["id"], "al-mine")
        self.assertEqual(ips, ["3.3.3.3", "4.4.4.4"])

    def test_unrelated_endpoint_is_never_adopted(self):
        f = FakeCSP(self.t, self.DEP, {"/api/universalinfra/v1/endpoints/": {"result": self.ep("demo-20261118-142548-3a3e38")},
                                       "/api/universalinfra/v1/accesslocations": {"results": []}})
        with self.assertRaises(self.t.Missing):
            f.csp.discover(allow_partial=True)
        ep, complete = f.csp.owned_endpoint()
        self.assertIsNone(ep)
        self.assertTrue(complete, "discovery accepts a single-object response as the whole list")
        self.assertFalse(f.csp.owned_endpoint(strict=True)[1], "cleanup never treats a single-object response as proof of absence")
        f2 = FakeCSP(self.t, self.DEP, {"/api/universalinfra/v1/endpoints/": {"results": [self.ep("demo-x")]},
                                        "/api/universalinfra/v1/accesslocations": {"results": []}})
        self.assertEqual(f2.csp.owned_endpoint(), (None, True))

    def test_tag_ownership_and_ambiguity(self):
        tagged = {"id": "e1", "name": "renamed", "tags": {"deployment-id": self.DEP}}
        f = FakeCSP(self.t, self.DEP, {"/api/universalinfra/v1/endpoints/": {"results": [tagged]}})
        self.assertEqual(f.csp.owned_endpoint()[0]["id"], "e1")
        f2 = FakeCSP(self.t, self.DEP, {"/api/universalinfra/v1/endpoints/": {"results": [tagged, self.ep(self.DEP)]}})
        with self.assertRaisesRegex(RuntimeError, "AMBIGUOUS"):
            f2.csp.owned_endpoint()

    def test_policy_never_silently_falls_back(self):
        pols = {"results": [{"id": 1, "name": "Default Global Policy", "is_default": True}, {"id": 2, "name": "Strict"}]}
        f = FakeCSP(self.t, self.DEP, {"/api/atcfw/": pols})
        self.assertEqual(f.csp.policy("Strict"), "2")
        self.assertEqual(f.csp.policy(None), "1")
        with self.assertRaisesRegex(RuntimeError, "not found.*available"):
            f.csp.policy("Typo Policy")
        f2 = FakeCSP(self.t, self.DEP, {"/api/atcfw/": {"results": [{"id": 9, "name": "Only"}]}})
        with self.assertRaisesRegex(RuntimeError, "No default"):
            f2.csp.policy(None)

    def test_tunnel_update_maps_primary_by_name_not_position(self):
        f = FakeCSP(self.t, self.DEP, {"/api/atcfw/": {"results": [{"id": 1, "is_default": True}]}})
        phys = lambda path, bid: [{"path": path, "credential_id": f"c-{path}", "bgp_configs": [{"id": bid, "asn": "64512"}]}]
        al = {"id": "al/1", "name": "site", "cloud_type": "AWS", "cloud_region": "eu-north-1",
              "tunnel_configs": [{"id": "t-sec", "name": "Sec", "physical_tunnels": phys("secondary", "b2")},
                                 {"id": "t-pri", "name": "Pri", "physical_tunnels": phys("primary", "b1")}]}
        ep = {"id": "ep/1", "universal_service_id": "us/1", "name": self.t.ownership_name(self.DEP)}
        f.csp.update(ep, al, ["1.1.1.1", "2.2.2.2"], {"dns_enabled": True, "dhcp_enabled": False, "threat_defense_enabled": False},
                     tunnel_cidrs=["169.254.21.0/30", "169.254.22.0/30"])
        tcs = {t["id"]: t["physical_tunnels"][0] for t in f.posts[0][1]["access_locations"]["update"][0]["tunnel_configs"]}
        self.assertEqual(tcs["t-pri"]["access_ip"], "1.1.1.1")
        self.assertEqual(tcs["t-sec"]["access_ip"], "2.2.2.2")
        self.assertEqual(tcs["t-pri"]["bgp_configs"][0]["cloud_cidr"], "169.254.21.0/30")
        al["tunnel_configs"].append({"id": "t-dup", "name": "Pri", "physical_tunnels": phys("primary", "b3")})
        with self.assertRaisesRegex(RuntimeError, "exactly"):
            f.csp.update(ep, al, ["1.1.1.1", "2.2.2.2"], {}, tunnel_cidrs=["a", "b"])

    def test_site_name_attached_to_another_endpoint_is_not_adopted(self):
        site = f"Infoblox-Sales-{self.DEP}-SITE"
        f = FakeCSP(self.t, self.DEP, {
            "/api/universalinfra/v1/endpoints/": {"results": [self.ep(self.DEP)]},
            "/api/universalinfra/v1/accesslocations": {"results": [{"id": "al-foreign", "name": site, "endpoint_id": "someone-else"}]}})
        ep, al, _ = f.csp.discover(allow_partial=True)
        self.assertIsNone(al)
        f2 = FakeCSP(self.t, self.DEP, {
            "/api/universalinfra/v1/endpoints/": {"results": [self.ep(self.DEP)]},
            "/api/universalinfra/v1/accesslocations": {"results": [{"id": "al-new", "name": site}]}})
        self.assertEqual(f2.csp.discover()[1]["id"], "al-new")

    def test_retry_waits_for_provisioning_owned_endpoint_instead_of_posting_again(self):
        mine = self.ep(self.DEP, cnames=[])
        calls = {"n": 0}
        def endpoints():
            calls["n"] += 1
            return {"results": [mine if calls["n"] == 1 else self.ep(self.DEP)]}
        f = FakeCSP(self.t, self.DEP, {})
        locations = {"results": [{"id": "al", "endpoint_id": f"{self.DEP}-id"}]}
        f.csp.get = lambda path: endpoints() if path.startswith("/api/universalinfra/v1/endpoints/") else locations
        f.csp.cfg = {"service_location": "X", "poll_interval_seconds": 0, "provision_timeout_seconds": 5}
        svc = {"dns": "10.20.1.3", "neighbours": ["10.20.1.4", "10.20.1.5"]}
        ep, al, ips, created = f.csp.ensure("eu-north-1", {"tunnel_inside_cidrs": ["169.254.21.0/30", "169.254.22.0/30"]}, ["a", "b"], svc)
        self.assertEqual(f.posts, [], "an owned endpoint that is still provisioning must never be created twice")
        self.assertEqual(ips, ["3.3.3.3", "4.4.4.4"])
        self.assertTrue(created)

    def test_http_errors_never_include_the_response_body(self):
        e = self.t.CSPHTTPError("POST", "/api/x", 400, '{"error":"duplicate key name","value":"IbDemo_secret"}')
        self.assertNotIn("secret", str(e))
        self.assertIn("HTTP 400", str(e))
        self.assertIn("duplicate key name", e.body)

    def test_validation_errors_carry_a_redacted_reason(self):
        body = ('{"error":[{"message":"invalid service_location AWS Europe (Frankfurt) for psk IbDemoPSKvalue123"},'
                '{"message":"token abcdefghijklmnopqrstuvwxyz0123"}],"value":"IbDemo_secret"}')
        e = self.t.CSPHTTPError("POST", "/api/x", 400, body, ["IbDemoPSKvalue123", ""])
        msg = str(e)
        self.assertIn("HTTP 400", msg)
        self.assertIn("invalid service_location AWS Europe (Frankfurt)", msg)
        for leaked in ("IbDemoPSKvalue123", "abcdefghijklmnopqrstuvwxyz0123", "IbDemo_secret"):
            self.assertNotIn(leaked, msg)
        self.assertIn("[redacted]", msg)
        # other statuses and non-JSON bodies add nothing
        self.assertEqual(str(self.t.CSPHTTPError("GET", "/x", 401, '{"error":"bad key"}')), "CSP GET /x: HTTP 401")
        self.assertEqual(str(self.t.CSPHTTPError("GET", "/x", 400, "<html>oops</html>")), "CSP GET /x: HTTP 400")


class Realms(ToolCase):
    CFG = "platform: {aws_region: eu-north-1}\ninfoblox: {realm: %s, service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n"

    def tearDown(self):
        os.environ.pop("INFOBLOX_DEMO_REALM", None)
        super().tearDown()

    def test_validate_rejects_config_that_differs_from_pinned_runtime_realm(self):
        os.environ["INFOBLOX_DEMO_REALM"] = "eu"
        self.t.validate(self.t.yaml.safe_load(self.CFG % "eu"))
        with self.assertRaisesRegex(RuntimeError, "Runtime realm mismatch"):
            self.t.validate(self.t.yaml.safe_load(self.CFG % "us"))

    def test_deploy_refuses_deployment_created_against_another_portal(self):
        Path("config.yaml").write_text(self.CFG % "stage")
        self.state("demo-us-1", "bgp-attention", portal_url="https://csp.infoblox.com")
        self.t.Platform = lambda *a: self.fail("no AWS call may happen on a realm mismatch")
        with self.assertRaisesRegex(RuntimeError, "realm mismatch"):
            self.t.deploy(args())

    def test_legacy_record_without_portal_is_unknown_realm(self):
        # Not assumed US any more: the realm must be verified (demo migrate-realm) before any action, in every realm.
        for realm in ("us", "eu"):
            Path("config.yaml").write_text(self.CFG % realm)
            self.state("demo-legacy", "bgp-attention")
            self.t.Platform = lambda *a: self.fail("no AWS call may happen for an unknown realm")
            with self.assertRaisesRegex(RuntimeError, "UNKNOWN REALM: demo-legacy.*migrate-realm"):
                self.t.deploy(args())


class VpnReuse(ToolCase):
    DEP = "demo-vpn-1"

    def aws_with(self, vpn):
        ec2 = types.SimpleNamespace(describe_vpn_connections=lambda **kw: {"VpnConnections": [vpn]},
                                    create_vpn_connection=lambda **kw: self.fail("must not create a duplicate VPN"))
        return self.t.AWS(types.SimpleNamespace(ec2=ec2, region="eu-north-1"), {}, {"service_network": "10.20.1.0/24"})

    def vpn(self, **kw):
        base = {"VpnConnectionId": "vpn-1", "State": "available", "CustomerGatewayId": "cgw-1", "VpnGatewayId": "vgw-1",
                "Tags": [{"Key": "ManagedBy", "Value": self.t.MANAGED}, {"Key": "DeploymentId", "Value": self.DEP}, {"Key": "Name", "Value": f"{self.DEP}-vpn1"}],
                "Options": {"TunnelOptions": [{"TunnelInsideCidr": "169.254.21.0/30"}, {"TunnelInsideCidr": "169.254.99.0/30"}]}}
        base.update(kw)
        return base

    def test_matching_vpn_is_reused(self):
        self.assertEqual(self.aws_with(self.vpn()).vpn("cgw-1", "vgw-1", "169.254.21.0/30", "k", self.DEP, 1), "vpn-1")

    def test_vpn_on_other_gateway_or_cidr_blocks_instead_of_reusing(self):
        for bad in (self.vpn(CustomerGatewayId="cgw-old"), self.vpn(VpnGatewayId="vgw-x"),
                    self.vpn(Options={"TunnelOptions": [{"TunnelInsideCidr": "169.254.50.0/30"}]})):
            with self.assertRaisesRegex(RuntimeError, "RECONCILIATION BLOCKED"):
                self.aws_with(bad).vpn("cgw-1", "vgw-1", "169.254.21.0/30", "k", self.DEP, 1)


class SharedAllocation(ToolCase):
    """All realms share one AWS account, VPC and VGW, so network allocation must ignore the Infoblox realm."""
    CFG = "platform: {aws_region: eu-north-1}\ninfoblox: {realm: stage, service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n"

    def tearDown(self):
        os.environ.pop("INFOBLOX_DEMO_REALM", None)
        super().tearDown()

    def platform(self, cgw_nets=(), client_nets=(), vpn_cidrs=()):
        tag = lambda net, dep: [{"Key": "ManagedBy", "Value": self.t.MANAGED}, {"Key": "DeploymentId", "Value": dep}, {"Key": "ServiceNetwork", "Value": net}]
        ec2 = types.SimpleNamespace(
            describe_customer_gateways=lambda **kw: {"CustomerGateways": [{"State": "available", "Tags": tag(n, f"demo-cgw-{i}")} for i, n in enumerate(cgw_nets)]},
            describe_instances=lambda **kw: {"Reservations": [{"Instances": [{"Tags": tag(n, f"demo-vm-{i}")} for i, n in enumerate(client_nets)]}]},
            describe_vpn_connections=lambda **kw: {"VpnConnections": [{"State": "available", "Options": {"TunnelOptions": [{"TunnelInsideCidr": c}]}} for c in vpn_cidrs]})
        p = object.__new__(self.t.Platform)
        p.cfg = {"service_network_pool": {"cidr": "10.20.0.0/16", "prefix": 24}}
        p.ec2 = ec2
        p.shared = lambda dry=False: {"vpc_id": "vpc-1", "subnet_id": "subnet-1", "route_table_ids": ["rtb-1"]}
        return p

    def test_networks_of_every_realm_count_as_used(self):
        # Resources carry no realm tag: a US, an EU and a Sydney deployment all block their /24 for a Stage runtime.
        p = self.platform(cgw_nets=["10.20.0.0/24", "10.20.1.0/24"], client_nets=["10.20.2.0/24"])
        self.state("demo-local", "bgp-attention", service_network={"cidr": "10.20.3.0/24"}, portal_url="https://stage.csp.infoblox.com")
        for realm in ("us", "eu", "au", "stage"):
            os.environ["INFOBLOX_DEMO_REALM"] = realm
            self.assertEqual(p.used_service_networks(), {"10.20.0.0/24", "10.20.1.0/24", "10.20.2.0/24", "10.20.3.0/24"})
            self.assertEqual(p.reserve_service("demo-new")["cidr"], "10.20.4.0/24")

    def test_saved_plan_is_revalidated_against_shared_aws(self):
        p = self.platform(cgw_nets=["10.20.9.0/24"], vpn_cidrs=["169.254.41.0/30"])
        p.revalidate_plan("demo-ok", {"cidr": "10.20.8.0/24"}, ["169.254.40.0/30"])        # still free: accepted
        with self.assertRaisesRegex(RuntimeError, r"stale: service network 10\.20\.9\.0/24, tunnel CIDR 169\.254\.41\.0/30.*every Infoblox realm"):
            p.revalidate_plan("demo-old", {"cidr": "10.20.9.0/24"}, ["169.254.40.0/30", "169.254.41.0/30"])

    def test_deploy_refuses_stale_saved_plan_before_any_csp_call(self):
        Path("config.yaml").write_text(self.CFG)
        self.t.PLAN.parent.mkdir(parents=True, exist_ok=True)
        self.t.PLAN.write_text(json.dumps({"deployment_id": "demo-planned", "portal_url": "https://stage.csp.infoblox.com",
                                           "service_network": {"cidr": "10.20.9.0/24", "dns": "10.20.9.3", "neighbours": []},
                                           "tunnel_inside_cidrs": ["169.254.40.0/30", "169.254.41.0/30"]}))
        p = self.platform(cgw_nets=["10.20.9.0/24"])          # taken meanwhile by a deployment from another realm
        self.t.Platform = lambda cfg, vpn: p
        self.t.CSP = lambda *a, **kw: self.fail("a stale plan must not reach the Infoblox API")
        with self.assertRaisesRegex(RuntimeError, "Saved plan demo-planned is stale"):
            self.t.deploy(args())
        self.assertFalse(self.t.spath("demo-planned").exists())   # nothing checkpointed


class FakeEC2:
    def __init__(self, vpns=None, cgws=None, instances=None, sgs=None, fail=()):
        self.vpns = {v["VpnConnectionId"]: v for v in (vpns or [])}
        self.cgws = {g["CustomerGatewayId"]: g for g in (cgws or [])}
        self.instances = {i["InstanceId"]: i for i in (instances or [])}
        self.sgs = list(sgs or [])
        self.fail = set(fail)
        self.deleted = []

    def describe_vpn_connections(self, VpnConnectionIds=None, Filters=None):
        missing = [v for v in VpnConnectionIds or [] if v not in self.vpns]
        if missing:
            raise aws_error("InvalidVpnConnectionID.NotFound")
        return {"VpnConnections": [self.vpns[v] for v in VpnConnectionIds]}

    def delete_vpn_connection(self, VpnConnectionId):
        if VpnConnectionId in self.fail:
            raise aws_error("UnauthorizedOperation")
        self.vpns[VpnConnectionId]["State"] = "deleted"
        self.deleted.append(VpnConnectionId)

    def describe_customer_gateways(self, CustomerGatewayIds):
        return {"CustomerGateways": [self.cgws[g] for g in CustomerGatewayIds]}

    def delete_customer_gateway(self, CustomerGatewayId):
        self.cgws[CustomerGatewayId]["State"] = "deleted"
        self.deleted.append(CustomerGatewayId)

    def describe_instances(self, InstanceIds):
        return {"Reservations": [{"Instances": [self.instances[i]]} for i in InstanceIds if i in self.instances]}

    def terminate_instances(self, InstanceIds):
        for i in InstanceIds:
            self.instances[i]["State"] = {"Name": "terminated"}
            self.deleted.append(i)

    def get_waiter(self, name):
        return types.SimpleNamespace(wait=lambda **kw: None)

    def describe_security_groups(self, Filters):
        return {"SecurityGroups": self.sgs}

    def delete_security_group(self, GroupId):
        self.deleted.append(GroupId)


class Telemetry(ToolCase):
    def test_telemetry_matches_selected_tunnel_by_outside_ip(self):
        ec2 = FakeEC2(vpns=[{"VpnConnectionId": "vpn-1", "VgwTelemetry": [
            {"OutsideIpAddress": "9.9.9.9", "Status": "DOWN", "AcceptedRouteCount": 0},      # unselected tunnel first
            {"OutsideIpAddress": "1.1.1.1", "Status": "UP", "AcceptedRouteCount": 2, "StatusMessage": "2 BGP ROUTES"}]}])
        aw = self.t.AWS(types.SimpleNamespace(ec2=ec2, region="eu-north-1"), {}, {})
        tel = aw.telemetry(["vpn-1"], ["1.1.1.1"])
        self.assertEqual((tel[0]["status"], tel[0]["routes"]), ("UP", 2))
        self.assertTrue(aw.bgp_ready(tel))
        self.assertEqual(aw.telemetry(["vpn-1"], ["5.5.5.5"])[0]["status"], "UNKNOWN")

    def test_selected_tunnel_by_inside_cidr(self):
        vpn = {"VpnConnectionId": "vpn-1", "Options": {"TunnelOptions": [
            {"OutsideIpAddress": "9.9.9.9", "TunnelInsideCidr": "169.254.99.0/30"},
            {"OutsideIpAddress": "1.1.1.1", "TunnelInsideCidr": "169.254.21.0/30"}]}}
        self.assertEqual(self.t.AWS.selected_tunnel(vpn, "169.254.21.0/30")["OutsideIpAddress"], "1.1.1.1")
        self.assertIsNone(self.t.AWS.selected_tunnel(vpn, "169.254.50.0/30"))

    def test_wait_bgp_reports_timeout_and_persists_each_poll(self):
        ec2 = FakeEC2(vpns=[{"VpnConnectionId": "vpn-1", "VgwTelemetry": [{"OutsideIpAddress": "1.1.1.1", "Status": "DOWN"}]}])
        aw = self.t.AWS(types.SimpleNamespace(ec2=ec2, region="r"), {}, {})
        polls = []
        ok, tel = aw.wait_bgp(["vpn-1"], ["1.1.1.1"], timeout=0, on_poll=polls.append, interval=0)
        self.assertFalse(ok)
        self.assertEqual(len(polls), 1)
        self.assertEqual(tel[0]["status"], "DOWN")


class CspSafety(ToolCase):
    """Paging, CREATE recorded before the provisioning wait, ownership tags kept on UPDATE (no network calls)."""
    DEP = "demo-20261209-090000-c0ffee"

    def csp(self, pages=None, status400=False):
        c = self.t.CSP({"realm": "stage", "base_url": "https://stage.csp.infoblox.com"}, self.DEP)
        c.calls, c.posts = [], []
        def get(path):
            c.calls.append(path)
            if "_limit=" in path and status400: raise self.t.CSPHTTPError("GET", path, 400, "bad param")
            off = int(path.split("_offset=")[1]) if "_offset=" in path else 0
            return pages(off) if callable(pages) else pages
        c.get = get; c.post = lambda p, x: c.posts.append(x) or {}
        return c

    def eps(self, n, start=0):
        return [{"id": f"ep-{i}", "name": f"Infoblox-Sales-demo-other-{i}-Endpoint"} for i in range(start, start + n)]

    def test_list_pages_until_a_short_page(self):
        with mock.patch.object(self.t.CSP, "PAGE", 2):
            c = self.csp(lambda off: {"results": self.eps(2, off) if off < 4 else self.eps(1, off)})
            items, complete = c.list_all("/api/universalinfra/v1/endpoints/")
        self.assertEqual((len(items), complete), (5, True))
        self.assertEqual([p.split("?")[1] for p in c.calls], ["_limit=2&_offset=0", "_limit=2&_offset=2", "_limit=2&_offset=4"])

    def test_ignored_offset_cannot_prove_completeness(self):
        with mock.patch.object(self.t.CSP, "PAGE", 2):
            c = self.csp(lambda off: {"results": self.eps(2)})           # same page every time
            items, complete = c.list_all("/api/universalinfra/v1/endpoints/")
            self.assertEqual((len(items), complete), (2, False))
            with self.assertRaisesRegex(RuntimeError, "absence cannot be proven"):
                c.discover()
            with self.assertRaisesRegex(RuntimeError, "absence cannot be proven"):
                c.ensure("eu-north-1", {"tunnel_inside_cidrs": ["169.254.21.0/30", "169.254.22.0/30"]}, ["k1", "k2"],
                         {"dns": "10.20.9.3", "neighbours": ["10.20.9.4", "10.20.9.5"]})
            self.assertEqual(c.posts, [], "no CREATE when absence is unprovable")

    def test_paging_rejected_falls_back_but_never_proves_absence_for_cleanup(self):
        c = self.csp({"results": self.eps(3)}, status400=True)
        self.assertEqual(c.list_all("/api/universalinfra/v1/endpoints/")[1], True)
        self.assertEqual(c.list_all("/api/universalinfra/v1/endpoints/", strict=True)[1], False)

    def test_create_is_recorded_before_the_provisioning_wait(self):
        seen = []
        c = self.csp({"results": []})
        c.cfg = {**c.cfg, "service_location": "AWS US East (N. Virginia)", "provision_timeout_seconds": 0}
        with self.assertRaisesRegex(RuntimeError, "Timed out"):
            c.ensure("eu-north-1", {"tunnel_inside_cidrs": ["169.254.21.0/30", "169.254.22.0/30"]}, ["k1", "k2"],
                     {"dns": "10.20.9.3", "neighbours": ["10.20.9.4", "10.20.9.5"]}, on_created=seen.append)
        self.assertEqual(len(c.posts), 1); self.assertEqual(seen, [None])

    def test_resume_after_recorded_create_never_creates_again(self):
        Path("config.yaml").write_text("platform: {aws_region: eu-north-1}\ninfoblox: {realm: stage, service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n")
        self.state(self.DEP, "planned", portal_url="https://stage.csp.infoblox.com", csp_create_posted_at="2026-12-09T09:00:00Z",
                   service_network={"cidr": "10.20.9.0/24", "dns": "10.20.9.3", "neighbours": []}, tunnel_inside_cidrs=["169.254.40.0/30", "169.254.41.0/30"])
        p = object.__new__(self.t.Platform)
        p.shared = lambda dry=False: {"vpc_id": "vpc-1", "subnet_id": "s-1", "route_table_ids": ["rtb-1"]}
        self.t.Platform = lambda cfg, vpn: p
        fake = types.SimpleNamespace(discover=lambda **kw: (_ for _ in ()).throw(self.t.Missing()),
                                     ensure=lambda *a, **kw: self.fail("must not create again"))
        self.t.CSP = lambda *a, **kw: fake
        with self.assertRaisesRegex(RuntimeError, "recorded its NIOS-XaaS endpoint .* as created"):
            self.t.deploy(args())

    def test_update_keeps_ownership_tags_and_service_name(self):
        c = self.csp({"results": [{"id": 1, "is_default": True}]})
        phys = lambda path, bid: [{"path": path, "credential_id": f"c-{path}", "bgp_configs": [{"id": bid, "asn": "64512"}]}]
        al = {"id": "al/1", "name": "site", "cloud_type": "AWS", "cloud_region": "eu-north-1",
              "tunnel_configs": [{"id": "t-pri", "name": "Pri", "physical_tunnels": phys("primary", "b1")},
                                 {"id": "t-sec", "name": "Sec", "physical_tunnels": phys("secondary", "b2")}]}
        ep = {"id": "ep/1", "universal_service_id": "us/1", "name": self.t.ownership_name(self.DEP), "tags": {"team": "tme"},
              "universal_service": {"name": f"Infoblox-Sales-{self.DEP}", "tags": {"cost-center": "x"}}}
        c.update(ep, al, ["1.1.1.1", "2.2.2.2"], {"dns_enabled": True, "dhcp_enabled": False, "threat_defense_enabled": False})
        us, e = c.posts[0]["universal_service"], c.posts[0]["endpoints"]["update"][0]
        self.assertEqual(us["tags"], {"cost-center": "x", "managed-by": self.t.MANAGED, "deployment-id": self.DEP})
        self.assertEqual(us["name"], f"Infoblox-Sales-{self.DEP}")
        self.assertEqual(e["tags"], {"team": "tme"})


class AwsReconcile(ToolCase):
    """Demo client and VPN reuse never adopt or duplicate the wrong resource (no AWS calls)."""
    DEP = "demo-c-1"

    def aws(self, **ec2):
        return self.t.AWS(types.SimpleNamespace(ec2=types.SimpleNamespace(**ec2), region="eu-north-1", cfg={}), {}, {"vpc_id": "vpc-1", "subnet_id": "s-1"})

    def own(self, **kw):
        return {"Tags": [{"Key": "ManagedBy", "Value": self.t.MANAGED}, {"Key": "DeploymentId", "Value": self.DEP}], **kw}

    def test_retry_reuses_the_deployments_security_group(self):
        a = self.aws(describe_security_groups=lambda **kw: {"SecurityGroups": [self.own(GroupId="sg-1")]},
                     create_security_group=lambda **kw: self.fail("must not create a duplicate group"))
        self.assertEqual(a.client_sg(self.DEP), "sg-1")

    def test_foreign_group_with_the_same_name_blocks(self):
        a = self.aws(describe_security_groups=lambda **kw: {"SecurityGroups": [{"GroupId": "sg-x", "Tags": []}]})
        with self.assertRaisesRegex(RuntimeError, "not tagged for this deployment"):
            a.client_sg(self.DEP)

    def test_new_group_is_tagged_at_creation(self):
        made = {}
        a = self.aws(describe_security_groups=lambda **kw: {"SecurityGroups": []},
                     create_security_group=lambda **kw: made.update(kw) or {"GroupId": "sg-new"})
        self.assertEqual(a.client_sg(self.DEP), "sg-new")
        tags = {t["Key"]: t["Value"] for t in made["TagSpecifications"][0]["Tags"]}
        self.assertEqual((tags["DeploymentId"], tags["ManagedBy"]), (self.DEP, self.t.MANAGED))

    def test_stopped_client_is_started_not_duplicated_and_two_clients_block(self):
        started = []
        inst = lambda iid, state: {"InstanceId": iid, "State": {"Name": state}}
        a = self.aws(describe_instances=lambda **kw: {"Reservations": [{"Instances": [inst("i-1", "stopped")]}]},
                     start_instances=lambda **kw: started.append(kw["InstanceIds"]))
        self.assertEqual(a.client(self.DEP, "10.20.9.3"), "i-1"); self.assertEqual(started, [["i-1"]])
        two = self.aws(describe_instances=lambda **kw: {"Reservations": [{"Instances": [inst("i-1", "running"), inst("i-2", "running")]}]})
        with self.assertRaisesRegex(RuntimeError, "2 demo clients"):
            two.client(self.DEP, "10.20.9.3")

    def test_every_vpn_reuse_path_checks_the_cidr(self):
        wrong = {"VpnConnectionId": "vpn-w", "State": "available", "CustomerGatewayId": "cgw-1", "VpnGatewayId": "vgw-1",
                 "Tags": [{"Key": "ManagedBy", "Value": self.t.MANAGED}, {"Key": "DeploymentId", "Value": self.DEP}],
                 "Options": {"TunnelOptions": [{"TunnelInsideCidr": "169.254.50.0/30"}]}}
        # Not found by tag (eventual consistency), then found by the CGW/VGW lookup with the wrong CIDR.
        def describe(**kw):
            f = kw.get("Filters", [{}])[0].get("Name")
            return {"VpnConnections": [] if f == "tag:DeploymentId" else [wrong]}
        a = self.aws(describe_vpn_connections=describe, create_vpn_connection=lambda **kw: self.fail("must not create"))
        with self.assertRaisesRegex(RuntimeError, "RECONCILIATION BLOCKED.*customer gateway/VGW lookup"):
            a.vpn("cgw-1", "vgw-1", "169.254.21.0/30", "k", self.DEP, 1)
        # InvalidCidr.InUse, then the rediscovered same-named VPN carries a different CIDR.
        named = {**wrong, "Tags": wrong["Tags"] + [{"Key": "Name", "Value": f"{self.DEP}-vpn1"}]}
        calls = []
        def describe2(**kw):
            calls.append(1); f = kw.get("Filters", [{}])[0].get("Name")
            return {"VpnConnections": [named] if (f == "tag:DeploymentId" and len(calls) > 2) else []}
        b = self.aws(describe_vpn_connections=describe2, create_vpn_connection=lambda **kw: (_ for _ in ()).throw(aws_error("InvalidCidr.InUse")))
        with self.assertRaisesRegex(RuntimeError, "RECONCILIATION BLOCKED.*InvalidCidr.InUse"):
            b.vpn("cgw-1", "vgw-1", "169.254.21.0/30", "k", self.DEP, 1)

    def test_leftover_plan_cannot_revive_a_cleaned_deployment(self):
        self.state("demo-old", "cleaned")
        self.t.PLAN.write_text(json.dumps({"deployment_id": "demo-old", "service_network": {"cidr": "10.20.9.0/24"}}))
        with self.assertRaisesRegex(RuntimeError, "is cleaned; it cannot be executed again"):
            self.t._select_deployment(args())


class ReadyGate(ToolCase):
    """READY only after BGP, VPC routes to the service IP and a DNS answer from it (no AWS/CSP/network calls)."""
    VGW, SIP = "vgw-1", "10.20.7.3"

    def rt(self, propagating=True, routes=()):
        return {"RouteTables": [{"PropagatingVgws": [{"GatewayId": self.VGW}] if propagating else [], "Routes": list(routes)}]}

    def aws(self, rt):
        ec2 = types.SimpleNamespace(describe_route_tables=lambda **kw: rt)
        a = object.__new__(self.t.AWS); a.ec2 = ec2; a.env = {"route_table_ids": ["rtb-1"]}
        return a

    def test_service_routes_need_propagation_and_an_active_route_via_the_vgw(self):
        route = {"DestinationCidrBlock": "10.20.7.3/32", "GatewayId": self.VGW, "State": "active", "Origin": "EnableVgwRoutePropagation"}
        self.assertTrue(self.aws(self.rt(routes=[route])).service_routes(self.VGW, self.SIP)[0])
        self.assertTrue(self.aws(self.rt(routes=[{**route, "DestinationCidrBlock": "10.20.7.0/24"}])).service_routes(self.VGW, self.SIP)[0])
        ok, why = self.aws(self.rt(propagating=False, routes=[route])).service_routes(self.VGW, self.SIP)
        self.assertFalse(ok); self.assertIn("propagation", why)
        for bad in ({**route, "State": "blackhole"}, {**route, "GatewayId": "vgw-other"}, {**route, "DestinationCidrBlock": "10.20.8.0/24"}):
            ok, why = self.aws(self.rt(routes=[bad])).service_routes(self.VGW, self.SIP)
            self.assertFalse(ok); self.assertIn("no active route", why)

    def test_dns_check_accepts_any_reply_and_reports_silence(self):
        import socket, struct
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); port = srv.getsockname()[1]
        def answer():
            data, addr = srv.recvfrom(512)
            srv.sendto(data[:2] + struct.pack("!BB", 0x81, 0x83) + data[4:], addr)   # NXDOMAIN still proves the service answers
        t = __import__("threading").Thread(target=answer, daemon=True); t.start()
        ok, detail = self.t.service_dns_check("127.0.0.1", port=port, timeout=5, interval=1)
        srv.close()
        self.assertTrue(ok, detail); self.assertIn("NXDOMAIN", detail)
        quiet = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); quiet.bind(("127.0.0.1", 0))
        ok, detail = self.t.service_dns_check("127.0.0.1", port=quiet.getsockname()[1], timeout=1, interval=0.3)
        quiet.close()
        self.assertFalse(ok); self.assertIn("no DNS reply", detail)

    def verify(self, bgp=True, routes=(True, "routes ok"), dns=(True, "dns ok")):
        tel = [{"outside_ip": "1.1.1.1", "status": "UP" if bgp else "DOWN", "routes": 2 if bgp else 0}]
        calls = []
        aw = types.SimpleNamespace(wait_bgp=lambda *a, **kw: (bgp, tel),
                                   service_routes=lambda vgw, ip: calls.append("routes") or routes)
        dns_check = lambda ip: calls.append("dns") or dns
        st = self.t._checkpoint("demo-r", "csp-tunnels-updated", None, service_ip=self.SIP)
        cfg = {"infoblox": {"provision_timeout_seconds": 1}}
        with mock.patch.object(self.t.time, "sleep", lambda s: None):
            try:
                out = self.t._verify_connectivity("demo-r", st, aw, ["vpn-1"], ["1.1.1.1"], self.VGW, cfg, dns_check=dns_check)
                return out, calls, None
            except SystemExit as e:
                return self.t._load_state("demo-r"), calls, e.code

    def test_ready_only_when_bgp_routes_and_dns_all_pass(self):
        st, calls, code = self.verify()
        self.assertEqual((st["phase"], code, calls), ("ready", None, ["routes", "dns"]))
        self.assertEqual(sorted(st["service_checks"]), ["bgp", "dns", "routes"])

    def test_bgp_up_but_no_dns_answer_is_attention_not_ready(self):
        st, calls, code = self.verify(dns=(False, "no DNS reply from 10.20.7.3 within 3s"))
        self.assertEqual((st["phase"], code), ("bgp-attention", self.t.EXIT_ATTENTION))
        self.assertIn("does not answer DNS", st["last_error"]); self.assertFalse(st["service_checks"]["dns"]["ok"])

    def test_missing_route_stops_before_dns(self):
        st, calls, code = self.verify(routes=(False, "rtb-1: no active route to 10.20.7.3 via vgw-1"))
        self.assertEqual((st["phase"], code), ("bgp-attention", self.t.EXIT_ATTENTION))
        self.assertNotIn("dns", calls); self.assertIn("cannot route", st["last_error"])

    def test_bgp_down_runs_no_further_checks(self):
        st, calls, code = self.verify(bgp=False)
        self.assertEqual((st["phase"], code, calls), ("bgp-attention", self.t.EXIT_ATTENTION, []))
        self.assertEqual(st["last_error"], "BGP readiness timeout")

    def printed(self, **kw):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf): self.verify(**kw)
        return buf.getvalue()

    def test_a_bgp_timeout_is_not_printed_as_ok(self):
        out = self.printed(bgp=False)
        self.assertIn("⚠ TIMED OUT: Waiting for selected IPsec/BGP tunnels", out)
        self.assertNotIn("OK Waiting for selected IPsec/BGP tunnels", out)

    def test_failed_route_and_dns_checks_are_not_printed_as_ok(self):
        out = self.printed(routes=(False, "rtb-1: no active route"))
        self.assertIn("OK Waiting for selected IPsec/BGP tunnels", out)
        self.assertIn("⚠ NOT CONFIRMED: Verifying VPC routes", out)
        out = self.printed(dns=(False, "no DNS reply"))
        self.assertIn("⚠ NO ANSWER: Checking that", out)
        out = self.printed()
        self.assertIn("OK Verifying VPC routes", out); self.assertNotIn("⚠", out)


class Cleanup(ToolCase):
    DEP = "demo-clean-1"

    def owned(self, extra=None):
        return [{"Key": "DeploymentId", "Value": self.DEP}, {"Key": "ManagedBy", "Value": self.t.MANAGED}] + (extra or [])

    def ec2(self, **kw):
        return FakeEC2(
            vpns=[{"VpnConnectionId": "vpn-1", "State": "available", "Tags": self.owned()}],
            cgws=[{"CustomerGatewayId": "cgw-1", "State": "available", "Tags": self.owned()}],
            instances=[{"InstanceId": "i-1", "State": {"Name": "running"}, "Tags": self.owned()}],
            sgs=[{"GroupId": "sg-1"}], **kw)

    def st(self):
        return {"deployment_id": self.DEP, "phase": "ready", "vpn_connection_ids": ["vpn-1"], "portal_url": "https://csp.infoblox.com",
                "customer_gateway_ids": ["cgw-1"], "client_instance_id": "i-1"}

    def test_owned_resources_deleted_and_verified(self):
        ec2 = self.ec2()
        self.assertEqual(self.t.cleanup_aws(ec2, self.st(), wait_timeout=0, interval=0), [])
        self.assertEqual(ec2.deleted, ["vpn-1", "cgw-1", "i-1", "sg-1"])

    def test_foreign_or_failed_resources_are_reported_not_hidden(self):
        ec2 = self.ec2(fail={"vpn-1"})
        ec2.cgws["cgw-1"]["Tags"] = [{"Key": "DeploymentId", "Value": "demo-someone-else"}]
        errors = self.t.cleanup_aws(ec2, self.st(), wait_timeout=0, interval=0)
        self.assertTrue(any("vpn-1" in e and "delete failed" in e for e in errors))
        self.assertTrue(any("cgw-1" in e and "untouched" in e for e in errors))
        self.assertNotIn("cgw-1", ec2.deleted)

    def run_cleanup(self, ec2, csp_result):
        self.t.save(self.DEP, self.st())
        self.t.SECRETS.mkdir()
        self.t.kpath(self.DEP).write_text('{"psks":["a","b"]}')
        Path("config.yaml").write_text("platform: {aws_region: eu-north-1}\ninfoblox: {service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n")
        self.t.Platform = lambda cfg, vpn: types.SimpleNamespace(ec2=ec2)
        self.t.cleanup_aws.__defaults__ = (0, 0)
        self.t.CSP.owned_endpoint = lambda self_, strict=False: csp_result
        self.t.CLEANUP_ENABLED = True   # these tests cover the verified-cleanup path kept for re-enabling
        return args(deployment_id=self.DEP)

    def test_cleanup_is_blocked_in_this_release_and_changes_nothing(self):
        a = self.run_cleanup(self.ec2(), (None, True))
        self.t.CLEANUP_ENABLED = False
        self.t.Platform = lambda cfg, vpn: self.fail("blocked cleanup must not touch AWS")
        with self.assertRaisesRegex(RuntimeError, "Cleanup is disabled"):
            self.t.cleanup(a)
        self.assertEqual(json.loads(self.t.spath(self.DEP).read_text())["phase"], "ready")
        self.assertTrue(self.t.kpath(self.DEP).exists())

    def test_failed_cleanup_keeps_phase_and_psks(self):
        a = self.run_cleanup(self.ec2(fail={"vpn-1"}), (None, True))
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            self.t.cleanup(a)
        st = json.loads(self.t.spath(self.DEP).read_text())
        self.assertEqual(st["phase"], "ready")
        self.assertTrue(st["cleanup_errors"])
        self.assertTrue(self.t.kpath(self.DEP).exists())

    def test_csp_still_present_means_aws_cleaned_not_cleaned(self):
        a = self.run_cleanup(self.ec2(), ({"name": "mine"}, True))
        with self.assertRaises(SystemExit) as cm:
            self.t.cleanup(a)
        self.assertEqual(cm.exception.code, self.t.EXIT_ATTENTION)
        st = json.loads(self.t.spath(self.DEP).read_text())
        self.assertEqual((st["phase"], st["csp_cleanup"]), ("aws-cleaned", "manual-required"))
        self.assertTrue(self.t.kpath(self.DEP).exists())
        # Operator removes the CSP service in the portal, then the GUI re-runs cleanup: AWS is not touched again.
        self.t.CSP.owned_endpoint = lambda self_, strict=False: (None, True)
        self.t.Platform = lambda cfg, vpn: self.fail("AWS must not be re-cleaned")
        self.t.cleanup(a)
        st = json.loads(self.t.spath(self.DEP).read_text())
        self.assertEqual((st["phase"], st["csp_cleanup"]), ("cleaned", "verified-absent"))
        self.assertFalse(self.t.kpath(self.DEP).exists())

    def test_unverifiable_csp_absence_is_not_treated_as_gone(self):
        a = self.run_cleanup(self.ec2(), (None, False))
        with self.assertRaises(SystemExit):
            self.t.cleanup(a)
        self.assertEqual(json.loads(self.t.spath(self.DEP).read_text())["csp_cleanup"], "unverified")


class Locking(ToolCase):
    def test_second_lock_refused_and_pid_preserved(self):
        fp = self.t._lock_for("demo-l")
        try:
            with self.assertRaisesRegex(RuntimeError, "ALREADY RUNNING"):
                self.t._lock_for("demo-l")
            self.assertEqual((self.t.STATE / "demo-l.lock").read_text(), str(os.getpid()))
            self.assertEqual(self.t._deployment_running("demo-l"), (True, str(os.getpid())))
        finally:
            fp.close()
        self.assertEqual(self.t._deployment_running("demo-l"), (False, None))
        fp = self.t._lock_for("demo-l")  # re-acquirable once released
        try:
            pass
        finally:
            fp.close()


if __name__ == "__main__":
    unittest.main()
