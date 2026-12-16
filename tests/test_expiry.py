"""Deployment lifetime (30 days by default): recorded expiry, the host expiry report and the Demo Center's view (no AWS or CSP calls; deletes nothing)."""
from __future__ import annotations

import calendar
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import demo_expiry

ISO = "%Y-%m-%dT%H:%M:%SZ"
iso = lambda t: time.strftime(ISO, time.gmtime(t))


class Report(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name) / "users"

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, runtime, depid, **st):
        d = self.root / runtime / "deployment" / "deployment-state"; d.mkdir(parents=True, exist_ok=True)
        (d / f"{depid}.json").write_text(json.dumps({"deployment_id": depid, **st}))

    def test_classification(self):
        now = time.time()
        self.put("alice", "demo-a", phase="ready", expires_at=iso(now - 60))
        self.put("alice", "demo-b", phase="bgp-attention", expires_at=iso(now + 3600))
        self.put("bob", "demo-c", phase="ready", created_at=iso(now - 3 * 86400))           # older record: created_at + 30 days
        self.put("bob", "demo-d", phase="planned")
        self.put("bob", "demo-e", phase="cleaned", expires_at=iso(now - 86400))             # nothing left to report
        rows = {r["deployment_id"]: r for r in demo_expiry.scan([str(self.root)], now)}
        self.assertEqual({k: v["status"] for k, v in rows.items()},
                         {"demo-a": "expired", "demo-b": "due-soon", "demo-c": "active", "demo-d": "unknown-expiry"})
        self.assertAlmostEqual(rows["demo-c"]["hours_left"], 27 * 24, delta=0.2)

    def test_report_is_written_to_the_shared_directory_and_nothing_is_deleted(self):
        self.put("alice", "demo-a", phase="ready", expires_at=iso(time.time() - 60))
        shared = Path(self.tmp.name) / "shared"
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_EXPIRY_ROOTS": str(self.root), "INFOBLOX_DEMO_SHARED_DIR": str(shared)}):
            self.assertEqual(demo_expiry.main([]), 0)
        rep = json.loads((shared / "expiry-report.json").read_text())
        self.assertEqual(rep["cleanup"], "disabled (report only)")
        self.assertEqual(rep["deployments"][0]["status"], "expired")
        self.assertTrue((self.root / "alice" / "deployment" / "deployment-state" / "demo-a.json").exists())


TOOL = Path(__file__).resolve().parents[1] / "backend" / "deployment" / "demo_tool.py"
try:
    import fcntl  # noqa: F401
    import botocore  # noqa: F401
    HAVE_ENGINE = True
except ImportError:  # pragma: no cover
    HAVE_ENGINE = False


@unittest.skipUnless(HAVE_ENGINE, "demo_tool requires fcntl/botocore (Linux runtime)")
class Recorded(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("demo_tool_expiry", TOOL)
        self.t = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {"INFOBLOX_API_KEY": "test-key-not-real"}):
            spec.loader.exec_module(self.t)

    def test_expiry_is_creation_plus_lifetime_and_kept_once_set(self):
        created = "2026-12-01T10:00:00Z"
        self.assertEqual(self.t._expires_at({"created_at": created}, {"platform": {}}), "2026-12-31T10:00:00Z")
        self.assertEqual(self.t._expires_at({"created_at": created}, {"platform": {"lifetime_days": 3}}), "2026-12-04T10:00:00Z")
        self.assertEqual(self.t._expires_at({"created_at": created, "expires_at": "2027-01-01T00:00:00Z"}, {"platform": {}}), "2027-01-01T00:00:00Z")
        new = calendar.timegm(time.strptime(self.t._expires_at(None, {"platform": {}}), ISO))
        self.assertAlmostEqual(new - time.time(), 30 * 86400, delta=120)


class WebView(unittest.TestCase):
    def test_demo_center_reports_expiry(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(Path(d))}):
            sys.modules.pop("demo_web.app", None); app = importlib.import_module("demo_web.app")
            v = app._expiry_view({"deployment_id": "demo-a", "expires_at": iso(time.time() - 2 * 3600)})
            sys.modules.pop("demo_web.app", None)
        self.assertEqual(v["status"], "expired"); self.assertLess(v["hours_left"], 0)


if __name__ == "__main__":
    unittest.main()
