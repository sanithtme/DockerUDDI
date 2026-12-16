"""Deployment lifetime: 30 days by default and one extension (20 days) from step 4, written under the engine's
deployment lock and never while a job runs. No AWS or CSP calls."""
from __future__ import annotations

import calendar
import fcntl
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

import demo_expiry
from test_access_codes import call
from test_deployment_lifecycle import ToolCase

T0 = 1_800_000_000.0
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
epoch = lambda s: calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))
DAY = 86400


class Defaults(ToolCase):
    def test_new_deployments_get_30_days_and_a_recorded_expiry_is_kept(self):
        self.assertEqual(demo_expiry.DEFAULT_LIFETIME_DAYS, 30)
        self.assertEqual(demo_expiry.EXTENSION_DAYS, 20)
        created = iso(T0)
        self.assertEqual(epoch(self.t._expires_at({"created_at": created}, {})), T0 + 30 * DAY)
        self.assertEqual(epoch(self.t._expires_at({"created_at": created}, {"platform": {"lifetime_days": 12}})), T0 + 12 * DAY)
        # an extended (or older 10-day) record keeps its expiry when the engine resumes it
        self.assertEqual(self.t._expires_at({"created_at": created, "expires_at": iso(T0 + 50 * DAY)}, {}), iso(T0 + 50 * DAY))
        self.assertEqual(demo_expiry.expiry_of({"created_at": created}), T0 + 30 * DAY)


class Extend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"; self.ws.mkdir(mode=0o700)
        self.sd = self.ws / "deployment" / "deployment-state"; self.sd.mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(self.ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.platform = {}
        self.p = mock.patch.object(self.app, "_platform", lambda: self.platform); self.p.start()

    def tearDown(self):
        self.p.stop(); self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def write(self, **kw):
        st = {"deployment_id": "demo-1", "phase": "ready", "created_at": iso(T0), "expires_at": iso(T0 + 30 * DAY), **kw}
        (self.sd / "demo-1.json").write_text(json.dumps(st))

    def saved(self):
        return json.loads((self.sd / "demo-1.json").read_text())

    def test_extends_once_from_the_current_expiry(self):
        self.write()
        v = self.app.extend_expiry(now=T0 + DAY)
        st = self.saved()
        self.assertEqual(epoch(st["expires_at"]), T0 + 50 * DAY)
        self.assertEqual((st["extended_at"], st["extended_by_days"], st["expires_at_before_extension"]), (iso(T0 + DAY), 20, iso(T0 + 30 * DAY)))
        self.assertEqual((v["extendable"], v["extended_at"]), (False, iso(T0 + DAY)))
        if os.name == "posix": self.assertEqual(os.stat(self.sd / "demo-1.json").st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError) as cm: self.app.extend_expiry(now=T0 + 2 * DAY)
        self.assertIn("extended once", str(cm.exception))
        self.assertEqual(epoch(self.saved()["expires_at"]), T0 + 50 * DAY)

    def test_an_expired_deployment_is_extended_from_now_and_an_old_10_day_record_from_its_expiry(self):
        self.write(expires_at=iso(T0 + 10 * DAY))
        self.app.extend_expiry(now=T0 + 12 * DAY)
        self.assertEqual(epoch(self.saved()["expires_at"]), T0 + 32 * DAY)

    def test_refused_when_switched_off_running_locked_or_inactive(self):
        self.write()
        self.platform = {"extension_days": 0}
        with self.assertRaises(ValueError): self.app.extend_expiry(now=T0)
        self.assertFalse(self.app._expiry_view(self.app._active_state())["extendable"])
        self.platform = {}
        busy = mock.Mock(); busy.poll.return_value = None
        with mock.patch.object(self.app, "_current", {"proc": busy}):
            with self.assertRaises(RuntimeError): self.app.extend_expiry(now=T0)
        with (self.sd / "demo-1.lock").open("a+") as lk:       # the engine holds the deployment lock
            fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
            with self.assertRaises(RuntimeError) as cm: self.app.extend_expiry(now=T0)
            self.assertIn("locked", str(cm.exception))
        self.assertNotIn("extended_at", self.saved())
        self.write(phase="cleaned")
        with self.assertRaises(ValueError): self.app.extend_expiry(now=T0)

    def test_api(self):
        self.write()
        srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            st, body = call(base + "/api/expiry/extend", "POST", {})
            self.assertEqual(st, 200); self.assertFalse(body["expiry"]["extendable"])
            self.assertEqual(call(base + "/api/expiry/extend", "POST", {})[0], 400)
        finally:
            srv.shutdown(); srv.server_close()


if __name__ == "__main__":
    unittest.main()
