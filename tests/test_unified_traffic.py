"""`demo traffic` as one command: discovery, correlation, DNS, Threat Defense and synthetic DHCP with the right
conditional behaviour (fake Asset Insights API and mock infrastructure; no network beyond localhost).

Zero eligible assets skips DNS and Threat Defense but keeps DHCP; a discovery failure is FAILED (never "zero assets")
and never falls back to an older inventory; a DNS or Threat Defense failure does not stop DHCP; repeated runs replace
the inventory instead of mixing tenants or deployments."""
from __future__ import annotations

import os
from unittest import mock

from fake_asset_api import build_records
from helpers import ApiCase

from demo_core.errors import AssetSourceError, DemoError
from orchestrator import DemoOptions, DemoOrchestrator


class UnifiedTraffic(ApiCase):
    def run_demo(self, cfg=None, **opts):
        lines = []
        summary = DemoOrchestrator(cfg or self.cfg(), emit=lines.append).run(DemoOptions(duration=1, **opts))
        return summary, {s["name"].split(". ", 1)[1]: s for s in summary["steps"]}, "\n".join(lines)

    def test_multiple_eligible_assets_run_every_module(self):
        summary, st, log = self.run_demo()
        self.assertEqual(st["Asset correlation"]["status"], "ok")
        self.assertGreater(st["Normal DNS activity"]["data"]["total"], 0)
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")
        self.assertIn("Assets discovered:", log); self.assertIn("Eligible assets:", log)
        self.assertNotIn("SKIPPED", st["Normal DNS activity"]["detail"])

    def test_exactly_one_eligible_asset(self):
        self.restart_api(records=build_records(1, extras=False))
        summary, st, _ = self.run_demo()
        self.assertEqual((summary["assets"], st["Asset discovery"]["data"]["eligible"]), (1, 1))
        self.assertIn("1 eligible asset", st["Asset correlation"]["detail"])

    def test_zero_assets_is_success_with_skipped_modules(self):
        self.restart_api(records=[])
        summary, st, log = self.run_demo()
        self.assertEqual(st["Asset discovery"]["status"], "ok")                  # not an error
        self.assertIn("Assets discovered: 0", log)
        for name in ("Asset correlation", "Normal DNS activity", "Threat Defense scenarios"):
            self.assertEqual(st[name]["status"], "skipped", name)
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")
        self.assertEqual(summary["result"], "COMPLETED WITH SKIPPED MODULES")
        self.assertIn("No eligible assets were discovered in the selected tenant.", log)

    def test_assets_without_a_usable_ip_are_not_eligible(self):
        self.restart_api(records=[r for r in build_records(0) if r["id"] == "asset-noip"])     # MAC only, no IP
        summary, st, _ = self.run_demo()
        self.assertEqual(st["Asset discovery"]["data"]["eligible"], 0)
        self.assertEqual(st["Normal DNS activity"]["detail"], "no eligible assets")
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")

    def _discovery_error(self, message):
        with mock.patch("asset_discovery.client.AssetInsightsClient.discover", side_effect=AssetSourceError(message)):
            return self.run_demo()

    def test_403_and_timeout_are_failures_not_zero_assets(self):
        for msg in ("HTTP 403 from /api/v1/assets/search (FORBIDDEN)", "Asset Insights request timed out after 30s"):
            summary, st, log = self._discovery_error(msg)
            self.assertEqual(st["Asset discovery"]["status"], "failed", msg)
            self.assertIn(msg.split(" (")[0], st["Asset discovery"]["detail"])
            self.assertNotIn("Assets discovered: 0", log)
            self.assertEqual(st["Normal DNS activity"]["status"], "skipped")
            self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")
            self.assertEqual(summary["result"], "COMPLETED WITH FAILURES")

    def test_failed_discovery_never_uses_the_previous_inventory(self):
        self.run_demo()                                                           # fills the store
        summary, st, _ = self._discovery_error("HTTP 401 from /api/v1/assets/search")
        self.assertEqual(summary["assets"], 0)
        self.assertEqual(st["Normal DNS activity"]["status"], "skipped")

    def test_repeated_runs_replace_the_inventory(self):
        self.run_demo()
        self.restart_api(records=build_records(2, extras=False))                 # another tenant or deployment
        summary, st, _ = self.run_demo()
        self.assertEqual(summary["assets"], 2)
        self.assertEqual(st["Asset discovery"]["data"]["assets"], 2)

    def test_dns_or_td_failure_does_not_stop_dhcp(self):
        with mock.patch("generators.dns.DNSTrafficGenerator.run", side_effect=DemoError("resolver unreachable")):
            summary, st, _ = self.run_demo()
        self.assertEqual(st["Normal DNS activity"]["status"], "failed")
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")
        with mock.patch("generators.threat_defense.ThreatDefenseGenerator.run", side_effect=DemoError("policy error")):
            summary, st, _ = self.run_demo(scenarios=["mixed-workload"])
        self.assertEqual(st["Threat Defense scenarios"]["status"], "failed")
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "ok")

    def test_dhcp_failure_is_reported(self):
        with mock.patch("orchestrator.runner.run_dhcp_operation", side_effect=DemoError("UDP 67 unavailable")):
            summary, st, _ = self.run_demo()
        self.assertEqual(st["Synthetic DHCP traffic"]["status"], "failed")
        self.assertEqual(summary["result"], "COMPLETED WITH FAILURES")
