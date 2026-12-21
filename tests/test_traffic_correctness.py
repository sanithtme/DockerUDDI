"""Traffic tells the right story (no network, AWS or CSP calls).

- Normal DNS never queries TIDE threat domains.
- TIDE domains of a suspicious class feed the suspicious-domain scenario; the GUI offers a scenario only when it has domains.
- high-volume-dns is not offered (the generated config disables it for safety).
- The full demo's DHCP uses synthetic identities with this runtime's MAC prefix, never Asset Insights devices.
- Every DHCP result records its Discover / Offer / Request / ACK (or NAK) counts."""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from helpers import TmpCase, make_asset, make_cfg
from test_dhcp_native import MAC, NativeCase

from demo_core.config import DraConfig
from generators.dhcp import DRADHCPProvider, default_mac_prefix, synthetic_clients
from generators.tide import TideClient

ROOT = Path(__file__).resolve().parents[1]


def telemetry_config(**integ):
    spec = importlib.util.spec_from_file_location("unified_demo_tc", ROOT / "backend" / "unified_demo.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    cfg = yaml.safe_load((ROOT / "config" / "unified.example.yaml").read_text())
    cfg.setdefault("telemetry_integration", {}).update(integ)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.yaml"; p.write_text(yaml.safe_dump(cfg))
        return m.build_telemetry_config(p, {"deployment_id": "demo-1", "service_ip": "10.20.7.3",
                                            "portal_url": "https://csp.infoblox.com", "phase": "ready"})


class NormalDns(unittest.TestCase):
    def test_normal_traffic_does_not_use_the_tide_snapshot(self):
        dns = telemetry_config()["dns"]
        self.assertNotIn("domains_file", dns)
        self.assertIn("host1.1.acmesystems.com", dns["normal_domains"])      # this deployment's own zone (<short id>.acmesystems.com)
        self.assertTrue(all("tide" not in d for d in dns["normal_domains"]))

    def test_configured_normal_domains_are_used(self):
        dns = telemetry_config(normal_domains=["portal.acme.example"])["dns"]
        self.assertEqual(dns["normal_domains"][0], "portal.acme.example")

    def test_normal_selector_never_returns_threat_domains(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d); (tmp / "state").mkdir()
            (tmp / "state" / "tide_domains.json").write_text(json.dumps({"domains": [{"name": "evil.example", "category": "blocked"}]}))
            cfg = make_cfg(tmp, dns={"server": "10.20.7.3", "normal_domains": ["www.example.com", "host1.demo.internal"]})
            from generators.dns import DNSTrafficGenerator
            sel = DNSTrafficGenerator(cfg).selector_for_profile("normal")
            import random
            rng = random.Random(7)
            names = {sel.pick(rng, make_asset(i))[0] for i in range(1, 40)}
        self.assertNotIn("evil.example", names); self.assertTrue(names <= {"www.example.com", "host1.demo.internal"})


class TideCategories(TmpCase):
    def test_suspicious_class_joins_the_suspicious_set(self):
        os.environ["INFOBLOX_API_KEY"] = "test-key-not-real"; self.addCleanup(os.environ.pop, "INFOBLOX_API_KEY", None)
        cfg = make_cfg(self.tmp, threat_defense={"tide": {"base_url": "https://csp.example.invalid"}})
        c = TideClient(cfg)
        c._get = lambda url: {"threat": [{"host": "a.example", "class": "Suspicious", "property": "Suspicious_Generic"},
                                         {"host": "b.example", "class": "MalwareC2", "property": "MalwareC2_Generic"}]}
        cats = {d.name: d.category for d in c.fetch().domains}
        self.assertEqual(cats, {"a.example": "suspicious", "b.example": "blocked"})


class WebScenarios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; (ws / "state").mkdir(parents=True)
        (ws / "state" / "tide_domains.json").write_text(json.dumps({"fetched_at": "t", "domains": [
            {"name": "a.example", "category": "blocked", "note": "TIDE MalwareC2/MalwareC2_Generic"},
            {"name": "b.example", "category": "blocked", "note": "TIDE Phishing/Phishing_Generic"}]}))
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws)}); self.env.start()
        sys.modules.pop("demo_web.app", None); self.app = importlib.import_module("demo_web.app")

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_tide_view_groups_by_class_and_counts_scenario_sets(self):
        t = self.app._tide_view()
        self.assertEqual(dict(t["by_category"]), {"MalwareC2": 1, "Phishing": 1})
        self.assertEqual(t["scenario_sets"], {"blocked": 2, "suspicious": 0})

    def test_high_volume_is_not_offered(self):
        self.assertNotIn("high-volume-dns", self.app.TD_SCENARIOS)
        with self.assertRaisesRegex(ValueError, "unknown Threat Defense scenario"):
            self.app.telemetry_plan("td", {"scenario": "high-volume-dns"})


class SyntheticDhcp(unittest.TestCase):
    def test_clients_use_the_assigned_prefix_and_are_tagged(self):
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_DHCP_MAC_PREFIX": "02:5a:c3"}):
            self.assertEqual(default_mac_prefix(), "02:5a:c3")
            cs = synthetic_clients(3)
        self.assertEqual([c.mac for c in cs], ["02:5a:c3:00:00:01", "02:5a:c3:00:00:02", "02:5a:c3:00:00:03"])
        self.assertTrue(all("demo-synthetic" in c.tags and c.asset_id.startswith("demo-dhcp-") for c in cs))

    def test_cli_default_prefix_matches_the_gui(self):
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_DHCP_MAC_PREFIX": "02:aa:bb"}):
            sys.modules.pop("demo_cli.main", None)
            m = importlib.import_module("demo_cli.main")
            ns = m.build_parser().parse_args(["dhcp", "synthetic"]) if hasattr(m, "build_parser") else None
            sys.modules.pop("demo_cli.main", None)
        if ns is not None:
            self.assertEqual(ns.mac_prefix, "02:aa:bb")


class Dora(NativeCase):
    def test_native_request_counts_each_message(self):
        res = self.provider().request(make_asset(1))
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.dora, {"discover": 1, "offer": 1, "request": 1, "ack": 1})

    def test_native_discover_counts_offer_only(self):
        self.assertEqual(self.provider().discover(make_asset(1)).dora, {"discover": 1, "offer": 1})

    def test_no_reply_still_records_the_discover(self):
        self.srv.stop()
        res = self.provider(timeout=0.2).request(make_asset(1))
        self.assertFalse(res.ok); self.assertEqual(res.dora, {"discover": 1})

    def test_dras_counters_are_parsed(self):
        out = "Discoveries sent:      1\nOffers Received:       1\nRequests sent:         1\nAcks Received:         1\nCompleted:             1\n"
        def runner(cmd, timeout):   # dras writes the lease line it was given with -o (observed format)
            Path(cmd[cmd.index("-o") + 1]).write_text(f"{cmd[cmd.index('-a') + 1]} 10.10.1.200     - 10.20.7.3       GIADDR:10.10.1.123\n")
            return subprocess.CompletedProcess(cmd, 0, out, "")
        p = DRADHCPProvider("10.20.7.3", DraConfig(relay_agent_ip="10.10.1.123", use_sudo=False, lease_dir=str(self.tmp / "d")), 67, runner=runner)
        res = p.perform("request", make_asset(1))      # the path the CLI and demo traffic use
        self.assertTrue(res.ok); self.assertEqual(res.dora, {"discover": 1, "offer": 1, "request": 1, "ack": 1})
        self.assertEqual((res.ip, res.outcome), ("10.10.1.200", "dora-complete"))


if __name__ == "__main__":
    unittest.main()
