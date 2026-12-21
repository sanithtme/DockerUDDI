"""Each deployment's DNS zone and DHCP scope are its own and mapped to its own NIOS-XaaS service.

- unified_demo.deployment_zones: '<short id>.<zone>' so deployments in one tenant never share a zone.
- unified_demo.dhcp_scope: the scope contains the relay (giaddr), else the server never answers.
- demo map: creates/confirms both, checks them, and records state/mapping.json for step 5.
"""
import argparse
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import TmpCase, make_cfg

from fake_ddi_api import KEY, start_fake_ddi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
ud = importlib.import_module("unified_demo")

DEP = "demo-20261210-143817-3b1f8e"


class ZoneName(unittest.TestCase):
    def test_per_deployment_zone(self):
        z = ud.deployment_zones(ud.DEFAULT_ZONES, DEP)
        self.assertEqual(z[0]["fqdn"], "3b1f8e.acmesystems.com.")
        self.assertEqual([r["name"] for r in z[0]["records"]], ["host1", "host2"])
        self.assertEqual(ud.DEFAULT_ZONES[0]["fqdn"], "acmesystems.com.")          # template untouched

    def test_idempotent(self):
        once = ud.deployment_zones(ud.DEFAULT_ZONES, DEP)
        self.assertEqual(ud.deployment_zones(once, DEP)[0]["fqdn"], "3b1f8e.acmesystems.com.")


class Scope(unittest.TestCase):
    def test_old_default_outside_the_relay_is_replaced(self):
        s = ud.dhcp_scope({"subnet": "10.40.0.0", "cidr": 24, "range_start": "10.40.0.100", "range_end": "10.40.0.200"}, "10.10.1.123", "10.10.1.0/24")
        self.assertEqual((s["subnet"], s["cidr"], s["range_start"], s["range_end"], s["derived"]), ("10.10.1.0", 24, "10.10.1.200", "10.10.1.220", True))

    def test_admin_scope_containing_the_relay_is_kept(self):
        s = ud.dhcp_scope({"subnet": "10.10.0.0", "cidr": 16, "range_start": "10.10.9.10", "range_end": "10.10.9.20"}, "10.10.1.123", "10.10.1.0/24")
        self.assertEqual((s["subnet"], s["cidr"], s["range_start"], s["derived"]), ("10.10.0.0", 16, "10.10.9.10", False))

    def test_relay_outside_the_client_subnet_uses_its_own_24(self):
        s = ud.dhcp_scope({}, "172.16.5.9", "10.10.1.0/24")
        self.assertEqual((s["subnet"], s["range_start"], s["range_end"]), ("172.16.5.0", "172.16.5.200", "172.16.5.220"))

    def test_range_never_contains_the_relay(self):
        s = ud.dhcp_scope({}, "10.10.1.210", "10.10.1.0/24")
        import ipaddress
        self.assertFalse(int(ipaddress.ip_address(s["range_start"])) <= int(ipaddress.ip_address("10.10.1.210")) <= int(ipaddress.ip_address(s["range_end"])))


class TelemetryConfig(unittest.TestCase):
    def test_generated_config_has_own_zone_and_derived_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.yaml"
            p.write_text("infoblox: {realm: us, base_url: 'https://csp.infoblox.com'}\n"
                         "platform: {shared_vpc: {client_subnet_cidr: 10.10.1.0/24}}\n"
                         "services: {dhcp_enabled: true}\n"
                         "telemetry_integration:\n  dhcp: {subnet: 10.40.0.0, cidr: 24, range_start: 10.40.0.100, range_end: 10.40.0.200, relay_agent_ip: 10.10.1.123}\n"
                         "  zones: {zones: [{fqdn: demo.internal., records: [{name: host1, type: A, rdata: {address: 10.99.0.10}}]}]}\n", encoding="utf-8")
            st = {"deployment_id": DEP, "service_ip": "10.20.8.3", "portal_url": "https://csp.infoblox.com"}
            with mock.patch.object(ud, "check_state", return_value="https://csp.infoblox.com"):
                cfg = ud.build_telemetry_config(p, st)
        self.assertEqual(cfg["zones"]["zones"][0]["fqdn"], "3b1f8e.acmesystems.com.")
        self.assertIn("host1.3b1f8e.acmesystems.com", cfg["dns"]["normal_domains"])
        self.assertEqual(cfg["ipam"]["ip_space"], DEP)
        self.assertEqual(cfg["ipam"]["subnets"][0]["address"], "10.10.1.0")
        self.assertEqual(cfg["ipam"]["subnets"][0]["ranges"][0], {"start": "10.10.1.200", "end": "10.10.1.220", "name": "demo-range"})


class MapCommand(TmpCase):
    def setUp(self):
        super().setUp()
        os.environ["INFOBLOX_API_KEY"] = KEY
        self.addCleanup(os.environ.pop, "INFOBLOX_API_KEY", None)
        self.api, self.url = start_fake_ddi()
        self.addCleanup(lambda: (self.api.shutdown(), self.api.server_close()))

    def cfg(self, relay="172.31.40.5"):
        zone = {"fqdn": "3b1f8e.demo.internal.", "records": [{"name": "host1", "type": "A", "rdata": {"address": "10.99.0.10"}}]}
        return make_cfg(self.tmp, zones={"enabled": True, "base_url": self.url, "dns_host": "dns/host/970601", "zones": [zone], "wait_seconds": 0},
                        ipam={"enabled": True, "base_url": self.url, "dhcp_host": "dhcp/host/4569789", "wait_seconds": 0, "ip_space": DEP,
                              "subnets": [{"address": "172.31.32.0", "cidr": 20, "ranges": [{"start": "172.31.47.100", "end": "172.31.47.120"}]}]},
                        dhcp={"server": "10.20.8.3", "dra": {"relay_agent_ip": relay}})

    def run_map(self, cfg, ok_rows=True):
        from demo_cli.main import cmd_map
        Row = type("Row", (), {})
        def verify(_self, *a, **k):
            r = Row(); r.ok = ok_rows; return [r]
        out = io.StringIO()
        with mock.patch("ddi_zones.ZoneManager.verify", verify), redirect_stdout(out):
            rc = cmd_map(cfg, argparse.Namespace(dry_run=False))
        return rc, out.getvalue(), json.loads((Path(cfg.reporting.state_dir) / "mapping.json").read_text())

    def test_maps_both_and_records_them(self):
        rc, out, m = self.run_map(self.cfg())
        self.assertEqual(rc, 0, out)
        self.assertEqual(m["ip_space"], DEP)
        self.assertEqual((m["dns"]["status"], m["dns"]["zones"], m["dns"]["served_by"]), ("ok", ["3b1f8e.demo.internal"], "dns/host/970601"))
        self.assertEqual(m["dns"]["records"], [{"name": "host1.3b1f8e.demo.internal", "type": "A", "value": "10.99.0.10"}])
        self.assertEqual((m["dhcp"]["status"], m["dhcp"]["served_by"], m["dhcp"]["subnets"]), ("ok", "dhcp/host/4569789", ["172.31.32.0/20"]))
        posts = [p.rsplit("/", 1)[-1] for meth, p, _q, _b in self.api.state.log if meth == "POST"]
        self.assertEqual(posts, ["auth_zone", "record", "ip_space", "subnet", "range"])

    def test_second_run_changes_nothing(self):
        self.run_map(self.cfg())
        n = len([1 for m, *_ in self.api.state.log if m != "GET"])
        rc, _out, m = self.run_map(self.cfg())
        self.assertEqual(rc, 0)
        self.assertEqual(len([1 for m2, *_ in self.api.state.log if m2 != "GET"]), n)
        self.assertFalse(m["dns"]["created"])

    def test_relay_outside_scope_fails_dhcp_only(self):
        rc, out, m = self.run_map(self.cfg(relay="10.10.1.123"))
        self.assertEqual(rc, 3)
        self.assertEqual(m["dns"]["status"], "ok")
        self.assertEqual(m["dhcp"]["status"], "failed")
        self.assertIn("outside the DHCP demo scope", m["dhcp"]["detail"])

    def test_zone_not_answering_is_a_warning(self):
        rc, _out, m = self.run_map(self.cfg(), ok_rows=False)
        self.assertEqual((rc, m["dns"]["status"]), (3, "warn"))


class WebPlumbing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "stage"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app"); self.ws = ws

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_map_action(self):
        self.assertEqual(self.app.telemetry_plan("map", {})[2], ["map"])
        self.assertIn("map", self.app.TELEMETRY_ACTIONS)

    def test_mapping_view_only_for_its_deployment(self):
        (self.ws / "state").mkdir()
        (self.ws / "state" / "mapping.json").write_text(json.dumps({"ip_space": DEP, "dns": {"status": "ok"}}))
        self.assertEqual(self.app._mapping_view({"deployment_id": DEP})["dns"]["status"], "ok")
        self.assertIsNone(self.app._mapping_view({"deployment_id": "demo-20261211-000000-aaaaaa"}))
        self.assertIsNone(self.app._mapping_view(None))
        (self.ws / "state" / "mapping.json").write_text(json.dumps({"ip_space": "demo-" + DEP, "dns": {"status": "ok"}}))
        self.assertEqual(self.app._mapping_view({"deployment_id": DEP})["dns"]["status"], "ok")   # older 'demo-demo-...' space

    def test_dhcp_scope_is_administrator_managed(self):
        for k in ("subnet", "cidr", "range_start", "range_end", "relay_agent_ip"):
            self.assertTrue(self.app.CONFIG_FIELDS[f"telemetry_integration.dhcp.{k}"].get("admin"), k)


if __name__ == "__main__":
    unittest.main()


class MapAfterDeploy(unittest.TestCase):
    """A deploy that ends READY maps the DNS zone and DHCP scope in the backend; a failed or dry-run deploy does not."""

    def run_main(self, rc, argv, map_rc=0):
        import unittest.mock as um
        ud = importlib.import_module("unified_demo")
        calls = []
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.yaml"
            cfg.write_text("infoblox: {}\n")
            with um.patch.object(ud, "deploy_cmd", return_value=rc), \
                 um.patch.object(ud, "write_telemetry_config", return_value=Path(d) / "t.yaml"), \
                 um.patch.object(ud, "telemetry", side_effect=lambda rest, gen: calls.append(rest) or map_rc), \
                 um.patch.object(sys, "argv", ["demo", "--config", str(cfg), *argv]):
                code = ud.main()
        return code, calls

    def test_ready_deploy_maps(self):
        self.assertEqual(self.run_main(0, ["deploy"]), (0, [["map"]]))

    def test_mapping_failure_keeps_the_deploy_result(self):
        self.assertEqual(self.run_main(0, ["deploy"], map_rc=3), (0, [["map"]]))

    def test_not_ready_or_dry_run_does_not_map(self):
        self.assertEqual(self.run_main(3, ["deploy"])[1], [])
        self.assertEqual(self.run_main(0, ["deploy", "--dry-run"])[1], [])
