"""Repeating traffic: one schedule per workspace, run by the container's timer thread. No jobs are started: the
launcher and the READY gate are fakes, and time is passed in."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_access_codes import call

T0 = 1_800_000_000.0
READY = {"deployment_id": "demo-1", "phase": "ready", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 - 86400))}


class Schedule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"; self.ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(self.ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith"}); self.env.start()
        os.environ.pop("INFOBLOX_API_KEY", None)   # another test may leave one behind; patch.dict restores it
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.state = dict(READY)
        self.p = mock.patch.object(self.app, "_active_state", lambda: self.state); self.p.start()
        self.launched = []
        self.launch = lambda action, body: (self.launched.append((action, body)) or {"id": f"j{len(self.launched)}"})
        self.ok = lambda: None

    def tearDown(self):
        self.p.stop(); self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def tick(self, t, gate=None, launch=None):
        return self.app.schedule_tick(t, launch=launch or self.launch, gate=gate or self.ok)

    def test_runs_now_then_every_interval_until_the_end(self):
        v = self.app.set_schedule("dns", {"limit": 10, "dry_run": True}, 720, 24, now=T0)
        self.assertEqual((v["label"], v["next_in"], v["body"]), ("DNS queries", 0, {"limit": 10}))   # dry run dropped
        self.assertEqual(self.tick(T0), "started")
        self.assertEqual(self.tick(T0 + 60), "waiting")
        self.assertEqual(self.tick(T0 + 720 * 60), "started")
        self.assertEqual(self.app.schedule_view(T0 + 720 * 60)["runs"], 2)
        self.assertEqual(self.tick(T0 + 24 * 3600), "ended")
        self.assertIsNone(self.app.schedule_view())
        self.assertEqual(self.launched, [("dns", {"limit": 10})] * 2)
        self.assertFalse((self.ws / "state" / "schedule.json").exists())

    def test_never_overlaps_and_waits_for_the_gate(self):
        self.app.set_schedule("traffic", {}, 60, 24, now=T0)
        def busy(action, body): raise RuntimeError("Another demo operation is already running")
        self.assertEqual(self.tick(T0, launch=busy), "busy")
        self.assertIn("Another operation", self.app.schedule_view(T0)["waiting"])
        self.assertEqual(self.tick(T0 + 20, gate=lambda: (412, {"error": "Enter and validate the Infoblox API key first"})), "blocked")
        self.assertIn("API key", self.app.schedule_view(T0)["waiting"])
        self.assertEqual(self.tick(T0 + 40), "started")
        self.assertIsNone(self.app.schedule_view(T0 + 40)["waiting"])

    def test_stops_with_the_deployment_and_at_expiry(self):
        self.app.set_schedule("dhcp", {"count": 5}, 60, 72, now=T0)
        until = self.app.schedule_view(T0)["until"]
        self.assertEqual(until, T0 + 72 * 3600)                                     # expiry (29 days away) is later
        self.state = dict(READY, deployment_id="demo-2")
        self.assertEqual(self.tick(T0), "ended")
        self.state = dict(READY, created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 - 30 * 86400 + 600)))
        v = self.app.set_schedule("dhcp", {"count": 5}, 60, 72, now=T0)
        self.assertAlmostEqual(v["until"], T0 + 600, delta=1)                      # capped at the deployment's expiry

    def test_bad_requests_are_refused_up_front(self):
        for args in (("deploy", {}, 60, 24), ("dns", {}, 15, 24), ("dns", {}, 60, 8), ("td", {"scenario": "nope"}, 60, 24)):
            with self.assertRaises(ValueError): self.app.set_schedule(*args, now=T0)
        self.state = dict(READY, phase="bgp-attention")
        with self.assertRaises(ValueError): self.app.set_schedule("dns", {}, 60, 24, now=T0)

    def test_survives_a_restart_and_holds_no_secret(self):
        self.app.set_schedule("dns", {"limit": 3}, 480, 168, now=T0)
        raw = (self.ws / "state" / "schedule.json").read_text()
        self.assertNotIn("key", raw.lower())
        if os.name == "posix": self.assertEqual(os.stat(self.ws / "state" / "schedule.json").st_mode & 0o777, 0o600)
        self.app._schedule = None
        self.app._load_schedule()
        self.assertEqual(self.app.schedule_view(T0)["every_minutes"], 480)
        self.app.stop_schedule(); self.assertIsNone(self.app.schedule_view())


class DefaultSchedule(Schedule):
    """Without any SE choice, a confirmed READY deployment repeats the full demo every hour until it expires."""
    def test_created_once_ready_and_keyed(self):
        no_key = lambda: (412, {"error": "Enter and validate the Infoblox API key first"})
        self.assertEqual(self.tick(T0, gate=no_key), "none")                 # waits for the key, creates nothing
        self.assertIsNone(self.app.schedule_view())
        self.assertEqual(self.tick(T0 + 20), "started")
        v = self.app.schedule_view(T0 + 20)
        self.assertEqual((v["action"], v["every_minutes"], v["hours"], v["auto"], v["label"]), ("traffic", 60, 0, True, "Full demo"))
        self.assertAlmostEqual(v["until"], T0 - 86400 + 30 * 86400, delta=1)     # until the deployment expires
        self.assertEqual(self.launched, [("traffic", {})])
        self.assertEqual(self.tick(T0 + 20 + 3600), "started")

    def test_not_for_an_unready_deployment(self):
        self.state = dict(READY, phase="bgp-attention")
        self.assertEqual(self.tick(T0), "none")
        self.assertIsNone(self.app.schedule_view())

    def test_stopped_default_is_not_recreated(self):
        self.tick(T0)
        self.app.stop_schedule()
        self.assertEqual(self.tick(T0 + 20), "none")
        self.assertIsNone(self.app.schedule_view())
        self.state = dict(READY, deployment_id="demo-2")                        # a new deployment gets the default again
        self.assertEqual(self.tick(T0 + 40), "started")

    def test_se_choice_wins(self):
        self.app.set_schedule("dns", {"limit": 3}, 480, 24, now=T0)
        self.assertEqual(self.tick(T0), "started")
        self.assertEqual(self.tick(T0 + 24 * 3600), "ended")
        self.assertEqual(self.tick(T0 + 24 * 3600 + 20), "none")             # no default after the SE's own schedule ended

    def test_config_can_turn_it_off_or_change_it(self):
        (self.ws / "config.yaml").write_text("telemetry_integration: {schedule_every_minutes: 0}\n", encoding="utf-8")
        self.assertEqual(self.tick(T0), "none")
        (self.ws / "config.yaml").write_text("telemetry_integration: {schedule_every_minutes: 480}\n", encoding="utf-8")
        self.assertEqual(self.tick(T0 + 20), "started")
        self.assertEqual(self.app.schedule_view(T0 + 20)["every_minutes"], 480)

    def test_until_expiry_follows_an_extension(self):
        self.tick(T0)
        self.state = dict(READY, extended_at="x", expires_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 + 49 * 86400)))
        self.tick(T0 + 60)
        until = self.app.schedule_view(T0 + 60)["until"]
        self.assertGreater(until, T0 + 40 * 86400)


class ScheduleApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith"}); self.env.start()
        os.environ.pop("INFOBLOX_API_KEY", None)   # another test may leave one behind; patch.dict restores it
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.p = mock.patch.object(self.app, "_active_state", lambda: dict(READY)); self.p.start()
        self.srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.p.stop()
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_set_show_and_stop(self):
        st, body = call(self.base + "/api/schedule", "POST", {"action": "traffic", "body": {"skip_dhcp": True}, "every_minutes": 60, "hours": 24})
        self.assertEqual((st, body["schedule"]["label"], body["schedule"]["every_minutes"]), (200, "Full demo", 60))
        self.assertEqual(call(self.base + "/api/schedule", "POST", {"action": "traffic", "every_minutes": 5, "hours": 24})[0], 400)
        st, body = call(self.base + "/api/schedule/stop", "POST", {})
        self.assertEqual((st, body["schedule"]), (200, None))
        self.assertIsNone(self.app.schedule_view())

    def test_run_endpoint_still_gates_traffic(self):
        st, body = call(self.base + "/api/run/dns", "POST", {"profile": "normal"})
        self.assertEqual(st, 412); self.assertIn("API key", body["error"])


if __name__ == "__main__":
    unittest.main()
