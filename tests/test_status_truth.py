"""What the Demo Center may call READY (no AWS, CSP or network calls).

A saved ``ready`` phase is not enough: READY needs this session's own deploy job, or a live reconciliation that found
both the AWS and the CSP side with every selected tunnel UP and routing. A partial reconciliation, tunnels down now,
or a reconciliation of a different record must not show READY, and traffic must stay blocked."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock


class StatusTruth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"; (self.ws / "deployment" / "deployment-state").mkdir(parents=True)
        os.chmod(self.ws, 0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(self.ws)}); self.env.start()
        os.environ.pop("INFOBLOX_API_KEY", None)
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.local = {"deployment_id": "demo-1", "phase": "ready", "vpn_connection_ids": ["vpn-a", "vpn-b"],
                      "aws_outside_ips": ["16.0.0.1", "16.0.0.2"], "service_ip": "10.20.7.3"}

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def rec(self, state, live_up=True, depid="demo-1"):
        tunnels = [{"outside_ip": ip, "status": "UP" if live_up else "DOWN", "routes": 2 if live_up else 0} for ip in self.local["aws_outside_ips"]]
        self.app._readiness = {"checked_at": time.time(), "reconciliation": {"state": state, "verified": True, "deployment_id": depid, "detail": "x",
                                                                             "live": {"tunnels": tunnels, "bgp_ready": live_up}}}

    def view(self, authed=True):
        return self.app._status_view(self.local, authed)

    def test_verified_with_live_tunnels_up_is_ready(self):
        self.rec("verified")
        v = self.view()
        self.assertTrue(v["ready_verified"]); self.assertEqual(v["status_source"], "live"); self.assertIsNotNone(v["verified_at"])

    def test_partial_reconciliation_is_never_ready(self):
        self.rec("partial")
        v = self.view()
        self.assertFalse(v["ready_verified"]); self.assertEqual(v["visible"], self.local)   # shown, but as needing review

    def test_tunnels_down_now_is_not_ready(self):
        self.rec("verified", live_up=False)
        self.assertFalse(self.view()["ready_verified"])

    def test_reconciliation_of_another_record_does_not_count(self):
        self.rec("verified", depid="demo-old")
        v = self.view()
        self.assertFalse(v["ready_verified"]); self.assertEqual(v["reconciliation"]["state"], "unverified")

    def test_no_key_or_no_check_is_not_ready(self):
        self.rec("verified")
        self.assertFalse(self.view(authed=False)["ready_verified"])
        self.app._readiness = None
        self.assertEqual(self.view()["status_source"], "checkpoint"); self.assertFalse(self.view()["ready_verified"])

    def test_this_sessions_deploy_job_is_trusted(self):
        self.app._readiness = None
        self.app._current = {"action": "deploy", "started": time.time() - 60}
        self.local["_mtime"] = time.time()
        v = self.view()
        self.assertTrue(v["ready_verified"]); self.assertEqual(v["status_source"], "job")

    def test_live_tunnels_match_by_outside_ip(self):
        vpns = [{"VpnConnectionId": "vpn-a", "VgwTelemetry": [{"OutsideIpAddress": "9.9.9.9", "Status": "UP", "AcceptedRouteCount": 5},
                                                              {"OutsideIpAddress": "16.0.0.1", "Status": "UP", "AcceptedRouteCount": 2}]},
                {"VpnConnectionId": "vpn-b", "VgwTelemetry": [{"OutsideIpAddress": "16.0.0.2", "Status": "UP", "AcceptedRouteCount": 0,
                                                              "StatusMessage": "IPSEC IS UP"}]}]
        live = self.app._live_tunnels(self.local, vpns)
        self.assertEqual([(t["status"], t["routes"]) for t in live["tunnels"]], [("UP", 2), ("UP", 0)])
        self.assertFalse(live["bgp_ready"])                         # IPsec up with 0 routes is not BGP ready

    def test_traffic_is_refused_until_ready_is_confirmed(self):
        (self.ws / "deployment" / "deployment-state" / "demo-1.json").write_text(json.dumps(self.local))
        self.app._session_api_key = "test-key-not-real"
        self.rec("partial")
        srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/run/dns", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json", "X-Infoblox-Demo": "1"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 409)
            self.assertIn("not confirmed live", json.loads(cm.exception.read())["error"])
            self.assertIsNone(self.app._current)                     # no job was started
        finally:
            srv.shutdown(); srv.server_close(); self.app._session_api_key = None


if __name__ == "__main__":
    unittest.main()
