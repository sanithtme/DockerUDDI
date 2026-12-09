"""Demo Center insights endpoint (discovery / TIDE / run results / traffic path) and the validated
discovery, DNS, DHCP and Threat Defense actions. No network, AWS or CSP calls."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

import yaml


class Insights(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / "state").mkdir(parents=True, mode=0o700)
        os.chmod(self.ws, 0o700)
        self.env = {k: os.environ.get(k) for k in ("INFOBLOX_DEMO_WORKSPACE", "INFOBLOX_API_KEY", "INFOBLOX_DEMO_DHCP_MAC_PREFIX")}
        os.environ["INFOBLOX_DEMO_WORKSPACE"] = str(self.ws)
        os.environ.pop("INFOBLOX_API_KEY", None)
        os.environ["INFOBLOX_DEMO_DHCP_MAC_PREFIX"] = "02:5a:c3"
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.seed()

    def tearDown(self):
        for k, v in self.env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        sys.modules.pop("demo_web.app", None)
        self.tmp.cleanup()

    def seed(self):
        from asset_store import JSONAssetStore
        from demo_core.ledger import RunLedger
        from demo_core.models import Asset
        JSONAssetStore(self.ws / "state" / "assets.json").upsert_many([
            Asset(asset_id="a1", hostname="ws-001", ip="10.30.0.11", ips=["10.30.0.11"], mac="00:1b:00:00:00:01", macs=["00:1b:00:00:00:01"],
                  device_type="Workstation", discovery_source="DHCP fingerprint,AWS"),
            Asset(asset_id="a2", hostname="prn-001", ip="10.30.0.12", ips=["10.30.0.12"], device_type="Printer", discovery_source="AWS"),
            Asset(asset_id="a3", hostname="cam-001", device_type="Camera", discovery_source="AWS"),
            Asset(asset_id="s1", hostname="demo-dhcp-0001", mac="02:5a:c3:00:00:01", macs=["02:5a:c3:00:00:01"], tags=["demo-synthetic"]),
        ])
        (self.ws / "state" / "tide_domains.json").write_text(json.dumps({"fetched_at": "2026-12-04T10:41:00Z", "domains": [
            {"name": "phish.example", "category": "Phishing"}, {"name": "c2.example", "category": "MalwareC2"}, {"name": "p2.example", "category": "Phishing"}]}))
        led = RunLedger(self.ws / "state" / "run_ledger.jsonl")
        led.append({"kind": "dns", "label": "normal", "started": "2026-12-08T10:00:00Z", "total": 300, "answered": 300, "failed": 0,
                    "rcodes": {"NOERROR": 300}, "source_mode": "spoof", "assets": [{"asset_id": "a1"}, {"asset_id": "a2"}], "errors": {}})
        led.append({"kind": "dhcp", "asset_id": "demo-dhcp-0001", "operation": "request", "ok": True, "mac": "02:5a:c3:00:00:01",
                    "ip": "10.40.0.101", "message": "ok", "command": ["dras", "-i", "10.20.7.3"], "output_excerpt": "Acks Received: 1"})
        (self.ws / "telemetry.config.yaml").write_text(yaml.safe_dump({
            "dns": {"server": "10.20.7.3", "source_mode": "spoof"},
            "dhcp": {"provider": "auto", "server": "10.20.7.3", "dra": {"relay_agent_ip": "10.10.1.123", "use_sudo": False}},
            "ipam": {"ip_space": "demo-demo-1", "subnets": [{"address": "10.40.0.0", "cidr": 24}]}}))

    def test_insights_summarise_inventory_tide_runs_and_traffic(self):
        v = self.app.insights_view()
        d = v["discovery"]
        self.assertEqual((d["assets"], d["synthetic"], d["with_ip"], d["with_mac"], d["distinct_ips"]), (3, 1, 2, 1, 2))
        self.assertEqual(dict(d["by_source"])["AWS"], 3)
        self.assertEqual([x["hostname"] for x in d["devices"]], ["cam-001", "prn-001", "ws-001"])
        self.assertEqual((v["tide"]["count"], dict(v["tide"]["by_category"])["Phishing"]), (3, 2))
        self.assertEqual([r["kind"] for r in v["runs"]], ["dhcp", "dns"])          # newest first
        self.assertNotIn("command", v["runs"][0]); self.assertNotIn("output_excerpt", v["runs"][0])
        self.assertEqual(v["runs"][1]["devices"], 2)
        t = v["traffic"]
        self.assertEqual((t["dns_source_mode"], t["dhcp"]["relay"], t["dhcp"]["ip_space"], t["dhcp"]["mac_prefix"]),
                         ("spoof", "10.10.1.123", "demo-demo-1", "02:5a:c3"))
        self.assertEqual(t["dhcp"]["subnets"], ["10.40.0.0/24"])

    def test_empty_workspace_has_no_inventory(self):
        for f in ("assets.json", "tide_domains.json", "run_ledger.jsonl"):
            (self.ws / "state" / f).unlink()
        v = self.app.insights_view()
        self.assertEqual((v["discovery"], v["tide"], v["runs"]), (None, None, []))

    def test_insights_need_an_api_key(self):
        srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/api/insights"
            self.assertEqual(json.loads(urllib.request.urlopen(url, timeout=5).read()), {"locked": True})
            self.app._session_api_key = "test-key-not-real"
            self.assertEqual(json.loads(urllib.request.urlopen(url, timeout=5).read())["discovery"]["assets"], 3)
        finally:
            self.app._session_api_key = None
            srv.shutdown(); srv.server_close()

    def test_validated_actions(self):
        plan = self.app.telemetry_plan
        self.assertEqual(plan("discover", {})[2], ["discover"])
        dns = plan("dns", {"profile": "normal", "source_mode": "edns", "limit": 5})[2]
        self.assertEqual(dns[dns.index("--source-mode") + 1], "edns")
        td = plan("td", {"scenario": "mixed-workload", "source_mode": "spoof"})[2]
        self.assertIn("--source-mode", td)
        self.assertNotIn("--source-mode", plan("td", {"scenario": "mixed-workload"})[2])
        with self.assertRaisesRegex(ValueError, "source_mode"):
            plan("dns", {"source_mode": "raw"})
        self.assertEqual(plan("zones", {"operation": "test", "limit": 3})[2][:4], ["zones", "test", "--limit", "3"])
        self.assertEqual(plan("ipam", {"operation": "leases"})[2][:2], ["ipam", "leases"])
        with self.assertRaisesRegex(ValueError, "ipam operation"):
            plan("ipam", {"operation": "destroy"})

    def test_test_query_only_for_known_devices_and_valid_names(self):
        plan = self.app.telemetry_plan
        label, kind, args = plan("dnsquery", {"asset_id": "a1", "name": "www.example.com", "qtype": "aaaa", "source_mode": "spoof"})
        self.assertEqual(kind, "traffic")
        self.assertEqual(args[:8], ["dns", "query", "--asset", "a1", "--name", "www.example.com", "--type", "AAAA"])
        self.assertEqual(plan("dnsquery", {"asset_id": "a1", "name": "auto", "qtype": "PTR"})[2][5], "auto")
        for bad, msg in (({"asset_id": "nobody", "name": "x.com"}, "inventory"), ({"asset_id": "a1", "name": "bad name;rm"}, "valid DNS name"),
                         ({"asset_id": "a1", "name": "x.com", "qtype": "ANY"}, "query type"), ({"asset_id": "a1", "name": "x.com", "count": 99}, "count")):
            with self.assertRaisesRegex(ValueError, msg):
                plan("dnsquery", bad)

    def test_portal_proxies_insights(self):
        import workspace_web.app as wa
        self.assertIn("/insights", wa.PROXY_GET)


if __name__ == "__main__":
    unittest.main()
