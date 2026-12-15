"""Live stage progress of a `demo traffic` run, parsed from the runner's own output (demo_web.app.traffic_stages).

The runner (orchestrator/runner.py) prints '== N. name' when a stage starts and '   <mark> detail' as the stage's
last line, with ✓ ⚠ ✗ or SKIPPED. Lines in between ('   - PASS …', '   ! …', plain text) must not end a stage.
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

OUT = """Infrastructure: xaas  DNS target: 10.20.3.3:53  dry-run: False

== 1. Deployment readiness
   - PASS dns: answers
   ✓ 3 checks, 0 failed

== 2. Asset discovery
   Assets discovered: 12
   Eligible assets: 9  (excluded: 3, no usable IP)
   ⚠ 14 raw -> 12 assets (0 duplicates merged, 1 bad IP, 0 bad MAC); 9 with a usable private IP (used for DNS and Threat Defense); 12 with a MAC (not used: DHCP traffic uses synthetic clients)

== 3. Threat intelligence (TIDE)
   SKIPPED --skip-td

== 4. Normal DNS activity
   ! something noisy
""".splitlines()


class TrafficStages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "stage"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_running_run(self):
        st = self.app.traffic_stages(OUT, running=True)
        self.assertEqual([s["name"] for s in st], ["Deployment readiness", "Asset discovery", "Threat intelligence (TIDE)", "Normal DNS activity"])
        self.assertEqual([s["status"] for s in st], ["ok", "warn", "skipped", "run"])
        self.assertEqual(st[0]["detail"], "3 checks, 0 failed")
        self.assertEqual(st[2]["detail"], "--skip-td")
        self.assertEqual(st[1]["n"], 2)

    def test_ended_without_mark_is_interrupted(self):
        st = self.app.traffic_stages(OUT, running=False)
        self.assertEqual(st[-1]["status"], "interrupted")
        self.assertEqual(st[0]["status"], "ok")

    def test_failed_stage(self):
        st = self.app.traffic_stages(["== 1. Deployment readiness", "   ✗ safety guard: no"], running=False)
        self.assertEqual((st[0]["status"], st[0]["detail"]), ("failed", "safety guard: no"))

    def test_no_stages_yet(self):
        self.assertEqual(self.app.traffic_stages(["Infrastructure: xaas"], running=True), [])

    def test_job_dict_adds_stages_only_for_traffic(self):
        log = Path(self.tmp.name) / "j.log"; log.write_text("\n".join(OUT), encoding="utf-8")
        job = {"id": "a", "action": "traffic", "label": "Full customer demo", "proc": None, "started": 0, "ended": 1, "log": str(log), "returncode": 0}
        self.assertEqual(len(self.app._job_dict(job)["stages"]), 4)
        job2 = dict(job, action="telemetry")
        self.assertNotIn("stages", self.app._job_dict(job2))


if __name__ == "__main__":
    unittest.main()
