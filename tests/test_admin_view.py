"""Administrator view of the Demo Center (no Docker, AWS or CSP calls).

Who is an administrator is decided by the Workspace Manager for each request: the Verified Access administrator list
when published with SSO, otherwise the controller's administrator code. The portal forwards the decision to the
workspace container, which trusts it only together with its runtime token."""
from __future__ import annotations

import importlib
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import web_guard


def call(url, method="GET", body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class AdminCode(unittest.TestCase):
    def setUp(self):
        import demo_workspace as dw
        self.dw = dw
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(dw, "REGISTRY", Path(self.tmp.name) / "workspaces.json"); self.p.start()
        dw._admin_ok.clear()

    def tearDown(self):
        self.p.stop(); self.tmp.cleanup()

    def test_issue_check_rotate_remove(self):
        self.assertFalse(self.dw.has_admin_code())
        self.assertFalse(self.dw.check_admin_code("anything"))
        code = self.dw.issue_admin_code()
        self.assertTrue(self.dw.has_admin_code())
        self.assertTrue(self.dw.check_admin_code(code))
        self.assertTrue(self.dw.check_admin_code(code))              # cached path
        self.assertFalse(self.dw.check_admin_code(code + "x"))
        self.assertFalse(self.dw.check_admin_code(""))
        new = self.dw.issue_admin_code()
        self.assertFalse(self.dw.check_admin_code(code))             # rotated: the old code stops working
        self.assertTrue(self.dw.check_admin_code(new))
        self.assertTrue(self.dw.remove_admin_code())
        self.assertFalse(self.dw.check_admin_code(new))
        self.assertFalse(self.dw.remove_admin_code())

    def test_only_a_salted_hash_is_stored_owner_only(self):
        code = self.dw.issue_admin_code()
        f = self.dw.admin_code_file()
        self.assertNotIn(code, f.read_text())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)

    def test_a_file_changed_behind_the_cache_is_rechecked(self):
        code = self.dw.issue_admin_code()
        self.assertTrue(self.dw.check_admin_code(code))
        # Another process rotates the code: the cached match must not survive the new hash.
        rec = json.loads(self.dw.admin_code_file().read_text()); rec["code_hash"] = "0" * 64
        self.dw.admin_code_file().write_text(json.dumps(rec))
        self.assertFalse(self.dw.check_admin_code(code))


class PortalDecision(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("workspace_web.app", None)
        self.wa = importlib.import_module("workspace_web.app")

    def test_local_mode_uses_the_administrator_code(self):
        with mock.patch.object(self.wa.dw, "check_admin_code", lambda c: c == "right"):
            self.assertTrue(self.wa.is_admin(None, "right"))
            self.assertFalse(self.wa.is_admin(None, "wrong"))
            self.assertFalse(self.wa.is_admin(None, None))

    def test_sso_mode_uses_the_signed_admin_list_never_a_code(self):
        with mock.patch.object(self.wa, "AUTH", {"signer": "x"}), \
             mock.patch.object(self.wa.dw, "check_admin_code", lambda c: True):
            self.assertTrue(self.wa.is_admin({"sub": "1", "email": "a@x", "admin": True}, None))
            self.assertFalse(self.wa.is_admin({"sub": "2", "email": "b@x", "admin": False}, "right"))
            self.assertFalse(self.wa.is_admin(None, "right"))

    def test_proxy_marks_admin_requests_itself(self):
        sent = []
        class R:
            status_code = 200
            def json(self): return {}
        def fake(method, url, json=None, headers=None, timeout=None):
            sent.append(dict(headers)); return R()
        rec = {"workspace": "sanith", "port": 18001, "runtime_token": "tok"}
        with mock.patch.object(self.wa, "get_record", lambda n: rec), \
             mock.patch.object(self.wa, "container_status", lambda r: "running"), \
             mock.patch.object(self.wa.requests, "request", fake):
            self.wa._proxy("sanith", "GET", "/api/config")
            self.wa._proxy("sanith", "GET", "/api/config", admin=True)
        self.assertNotIn(web_guard.ADMIN_HEADER, sent[0])
        self.assertEqual(sent[1][web_guard.ADMIN_HEADER], "1")
        self.assertEqual(sent[1][web_guard.RUNTIME_TOKEN_HEADER], "tok")

    def test_health_reports_the_view_and_browser_headers_are_not_forwarded(self):
        srv = self.wa.ThreadingHTTPServer(("127.0.0.1", 0), self.wa.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        seen = []
        try:
            with mock.patch.object(self.wa.dw, "check_admin_code", lambda c: c == "right"), \
                 mock.patch.object(self.wa.dw, "has_admin_code", lambda: True), \
                 mock.patch.object(self.wa, "may_open", lambda *a: True), \
                 mock.patch.object(self.wa, "_proxy", lambda *a, **k: (seen.append(k.get("admin")), (200, {}))[1]):
                _, h = call(base + "/api/health")
                self.assertEqual((h["admin"], h["admin_login"]), (False, "code"))
                _, h = call(base + "/api/health", headers={web_guard.ADMIN_CODE_HEADER: "right"})
                self.assertTrue(h["admin"])
                _, h = call(base + "/api/health", headers={web_guard.ADMIN_CODE_HEADER: "wrong"})
                self.assertFalse(h["admin"])
                # A browser cannot mark itself as administrator by sending the portal-to-container header.
                call(base + "/api/workspaces/sanith/config", headers={web_guard.ADMIN_HEADER: "1"})
                call(base + "/api/workspaces/sanith/config", headers={web_guard.ADMIN_CODE_HEADER: "right"})
            self.assertEqual(seen, [False, True])
        finally:
            srv.shutdown(); srv.server_close()


class ContainerTrust(unittest.TestCase):
    def start(self, token):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        env = {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith", "INFOBLOX_DEMO_RUNTIME_TOKEN": token}
        self.env = mock.patch.dict(os.environ, env); self.env.start()
        os.environ.pop("INFOBLOX_DEMO_ADMIN_EDIT", None)
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_admin_mark_needs_the_runtime_token(self):
        self.start("tok-not-real")
        tok = {web_guard.RUNTIME_TOKEN_HEADER: "tok-not-real"}
        code, cfg = call(self.base + "/api/config", headers=tok)
        self.assertEqual((code, cfg["admin_edit"]), (200, False))
        code, cfg = call(self.base + "/api/config", headers={**tok, web_guard.ADMIN_HEADER: "1"})
        self.assertEqual((code, cfg["admin_edit"]), (200, True))
        code, _ = call(self.base + "/api/config", headers={web_guard.ADMIN_HEADER: "1"})          # no token
        self.assertEqual(code, 401)
        code, cfg = call(self.base + "/api/config", headers=tok)                                   # not sticky
        self.assertFalse(cfg["admin_edit"])

    def test_administrator_parameters_follow_the_request(self):
        self.start("tok-not-real")
        tok = {web_guard.RUNTIME_TOKEN_HEADER: "tok-not-real", "X-Infoblox-Demo": "1", "Content-Type": "application/json"}
        change = {"values": {"platform.aws_region": "eu-west-1"}}
        code, body = call(self.base + "/api/config", "POST", change, tok)
        self.assertEqual(code, 400); self.assertIn("managed by the controller administrator", body["error"])
        code, body = call(self.base + "/api/config", "POST", change, {**tok, web_guard.ADMIN_HEADER: "1"})
        self.assertNotIn("managed by the controller administrator", json.dumps(body))

    def test_standalone_demo_web_ignores_the_mark(self):
        self.start("")                                  # `demo web` without the Workspace Manager: no runtime token
        code, cfg = call(self.base + "/api/config", headers={web_guard.ADMIN_HEADER: "1"})
        self.assertEqual((code, cfg["admin_edit"]), (200, False))
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_ADMIN_EDIT": "1"}):
            self.assertTrue(call(self.base + "/api/config")[1]["admin_edit"])


if __name__ == "__main__":
    unittest.main()
