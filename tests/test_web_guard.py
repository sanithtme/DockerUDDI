"""Isolation between SE runtimes in the Workspace Manager and the Demo Center (no Docker, AWS or CSP calls).

Covers the CSRF / DNS-rebinding guard on both servers, the runtime-identity check that stops the portal acting on the
wrong container, unique port allocation, no container recreate while a job runs, and one image tag for both entry
points."""
from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import web_guard

ROOT = Path(__file__).resolve().parents[1]


def call(url, method="GET", body=None, headers=None):
    """(status, json) for a request; HTTP errors are returned, not raised."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Guard(unittest.TestCase):
    OK = {"Host": "127.0.0.1:8787", "X-Infoblox-Demo": "1", "Content-Type": "application/json", "Content-Length": "2"}

    def test_loopback_hosts_on_any_port_pass(self):
        for host in ("127.0.0.1:8787", "localhost:9000", "[::1]:18001", "localhost"):
            self.assertIsNone(web_guard.rejection({**self.OK, "Host": host}, "POST"), host)
        self.assertIsNone(web_guard.rejection({"Host": "localhost:9000", "Origin": "http://localhost:9000"}, "GET"))

    def test_rebinding_and_cross_origin_are_refused(self):
        self.assertIn("Host not allowed", web_guard.rejection({"Host": "evil.example:8787"}, "GET"))
        self.assertIn("Host not allowed", web_guard.rejection({}, "GET"))
        self.assertIn("Cross-origin", web_guard.rejection({**self.OK, "Origin": "https://evil.example"}, "POST"))
        self.assertIn("Cross-origin", web_guard.rejection({**self.OK, "Origin": "null"}, "POST"))

    def test_post_needs_the_custom_header_and_json(self):
        self.assertIn("Missing X-Infoblox-Demo", web_guard.rejection({k: v for k, v in self.OK.items() if k != "X-Infoblox-Demo"}, "POST"))
        self.assertIn("application/json", web_guard.rejection({**self.OK, "Content-Type": "text/plain"}, "POST"))
        self.assertIsNone(web_guard.rejection({**self.OK, "Content-Length": "0", "Content-Type": ""}, "POST"))

    def test_extra_hosts_only_when_configured(self):
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WEB_ALLOWED_HOSTS": "demo.internal"}):
            self.assertIsNone(web_guard.rejection({**self.OK, "Host": "demo.internal"}, "POST"))
        self.assertIsNotNone(web_guard.rejection({**self.OK, "Host": "demo.internal"}, "POST"))


class DemoCenterServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith"})
        self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_simple_cross_site_post_cannot_start_anything(self):
        # What a foreign page can send without a preflight: text/plain, no custom header.
        code, body = call(self.base + "/api/run/deploy", "POST", {"new": True}, {"Content-Type": "text/plain"})
        self.assertEqual(code, 403); self.assertIn("X-Infoblox-Demo", body["error"])
        code, _ = call(self.base + "/api/credentials", "POST", {"infoblox_api_key": "x"}, {"Content-Type": "text/plain", "X-Infoblox-Demo": "1"})
        self.assertEqual(code, 403)
        self.assertIsNone(self.app._session_api_key)
        code, body = call(self.base + "/api/state", headers={"Host": "rebind.example:18000"})
        self.assertEqual(code, 403)

    def test_demo_center_requests_pass(self):
        import demo_account   # no network: the account lookup is faked
        with mock.patch.object(demo_account, "fetch", lambda url, key: {"name": "Test account", "id": "1"}):
            code, body = call(self.base + "/api/credentials", "POST", {"infoblox_api_key": "test-key-not-real"},
                              {"Content-Type": "application/json", "X-Infoblox-Demo": "1"})
        self.assertEqual((code, body.get("configured")), (200, True))
        self.app._session_api_key = None

    def test_wrong_runtime_is_refused_and_health_names_the_runtime(self):
        code, body = call(self.base + "/api/state", headers={"X-Infoblox-Demo-Runtime": "someone-else"})
        self.assertEqual(code, 409); self.assertEqual(body["runtime_id"], "sanith")
        code, body = call(self.base + "/api/job/stop", "POST", {}, {"Content-Type": "application/json", "X-Infoblox-Demo": "1",
                                                                     "X-Infoblox-Demo-Runtime": "someone-else"})
        self.assertEqual(code, 409)
        self.assertEqual(call(self.base + "/api/health", headers={"X-Infoblox-Demo-Runtime": "sanith"})[1]["runtime_id"], "sanith")


class WorkspaceManagerServer(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("workspace_web.app", None)
        self.wa = importlib.import_module("workspace_web.app")
        self.srv = self.wa.ThreadingHTTPServer(("127.0.0.1", 0), self.wa.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def test_cross_site_install_or_deploy_is_refused(self):
        with mock.patch.object(self.wa, "start_install", side_effect=AssertionError("must not start")), \
             mock.patch.object(self.wa, "_proxy", side_effect=AssertionError("must not proxy")):
            for path in ("/api/workspaces/install", "/api/workspaces/sanith/run/deploy", "/api/workspaces/sanith/credentials"):
                code, _ = call(self.base + path, "POST", {"workspace": "x"}, {"Content-Type": "text/plain"})
                self.assertEqual(code, 403, path)
            code, _ = call(self.base + "/api/workspaces", headers={"Host": "rebind.example"})
            self.assertEqual(code, 403)


class Ports(unittest.TestCase):
    def setUp(self):
        import demo_workspace as dw
        self.dw = dw
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(dw, "REGISTRY", Path(self.tmp.name) / "workspaces.json"),
                        mock.patch.object(dw, "BASE", Path(self.tmp.name) / "users"),
                        mock.patch.object(dw, "SHARED", Path(self.tmp.name) / "shared"),
                        mock.patch.object(dw, "container_status", lambda r: "not-created"),
                        mock.patch.object(dw, "_port_bound", lambda p: False)]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in self.patches: p.stop()
        self.tmp.cleanup()

    def test_colliding_names_get_distinct_ports_and_keep_them(self):
        with mock.patch.object(self.dw, "port_for", lambda name: 18500):
            a = self.dw.claim_port(self.dw.record("alice", "A", "eu"))
            b = self.dw.claim_port(self.dw.record("bob", "B", "us"))
            self.assertEqual((a["port"], b["port"]), (18500, 18501))
            self.assertEqual(self.dw.record("bob", "B", "us")["port"], 18501)        # registered port is kept
            self.assertEqual(self.dw.claim_port(self.dw.record("alice", "A", "eu"))["port"], 18500)

    def test_bound_ports_are_skipped(self):
        with mock.patch.object(self.dw, "port_for", lambda name: 18600), \
             mock.patch.object(self.dw, "_port_bound", lambda p: p == 18600):
            self.assertEqual(self.dw.claim_port(self.dw.record("carol", "C", "au"))["port"], 18601)

    def test_registry_refuses_a_duplicate_port(self):
        with mock.patch.object(self.dw, "port_for", lambda name: 18700):
            self.dw.claim_port(self.dw.record("alice", "A", "eu"))
            dup = self.dw.record("dave", "D", "eu")                                   # unclaimed: hash candidate 18700
            with self.assertRaisesRegex(RuntimeError, "already allocated to workspace alice"):
                self.dw.save_registry(dup)

    def test_health_from_another_runtime_is_refused(self):
        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                b = json.dumps({"ok": True, "runtime_id": "alice"}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def log_message(self, *a): pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Other)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = {**self.dw.record("bob", "B", "us"), "port": srv.server_address[1]}
            with self.assertRaisesRegex(RuntimeError, "answered by runtime 'alice', not 'bob'"):
                self.dw.wait_health(r, timeout=5)
            self.assertEqual(self.dw.wait_health({**r, "workspace": "alice"}, timeout=5)["runtime_id"], "alice")
        finally:
            srv.shutdown(); srv.server_close()


class NoRecreateDuringJob(unittest.TestCase):
    def test_customer_change_does_not_remove_a_busy_container(self):
        import demo_workspace as dw
        cmds = []
        def fake_run(cmd, *a, **kw):
            cmds.append(list(cmd)); return subprocess.CompletedProcess(cmd, 0, "", "")
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(dw, "REGISTRY", Path(tmp) / "workspaces.json"), mock.patch.object(dw, "BASE", Path(tmp) / "users"), \
             mock.patch.object(dw, "SHARED", Path(tmp) / "shared"), \
             mock.patch.object(dw.subprocess, "run", fake_run), mock.patch.object(dw, "container_drift", lambda r: []), \
             mock.patch.object(dw, "container_status", lambda r: "running"), mock.patch.object(dw, "_port_bound", lambda p: False), \
             mock.patch.object(dw, "job_running", lambda r: True), mock.patch.object(dw, "wait_health", lambda r: {"ok": True}):
            dw.save_registry({**dw.record("sanith", "Old customer", "eu"), "realm": "eu"})
            r = dw.create("sanith", "New customer", build_if_missing=False, realm="eu")
        self.assertFalse([c for c in cmds if c[:2] == ["docker", "rm"]], cmds)
        self.assertEqual(r["customer"], "Old customer")


class OneImage(unittest.TestCase):
    def test_portal_and_installer_use_the_same_image_tag(self):
        import demo_workspace as dw
        installer = re.search(r'^IMAGE="([^"]+)"', (ROOT / "install-demo.sh").read_text(), re.M).group(1)
        self.assertEqual(installer, "infoblox-nios-xaas-demo-backend-mvp:1.3.0")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INFOBLOX_DEMO_IMAGE", None)
            self.assertEqual(importlib.reload(dw).IMAGE, installer)


if __name__ == "__main__":
    unittest.main()
