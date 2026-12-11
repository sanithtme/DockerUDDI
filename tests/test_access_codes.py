"""One SE cannot open, inspect or change another SE's workspace through the Workspace Manager or the container port
(no Docker, AWS or CSP calls).

Covers access codes (issued once, stored as a salted hash, rotated by an administrator), the filtered workspace list,
refusal of every workspace route without the code, legacy workspaces, the per-container runtime token, and secrets never
appearing in any output."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock


def call(url, method="GET", body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    h = {"Content-Type": "application/json", "X-Infoblox-Demo": "1", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Base(unittest.TestCase):
    def setUp(self):
        import demo_workspace as dw
        self.dw = dw
        self.tmp = tempfile.TemporaryDirectory(); t = Path(self.tmp.name)
        self.patches = [mock.patch.object(dw, "REGISTRY", t / "workspaces.json"), mock.patch.object(dw, "BASE", t / "users"),
                        mock.patch.object(dw, "SHARED", t / "shared"), mock.patch.object(dw, "container_status", lambda r: "running"),
                        mock.patch.object(dw, "_port_bound", lambda p: False)]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in self.patches: p.stop()
        self.tmp.cleanup()

    def make(self, name):
        r = self.dw.record(name, f"{name} demo", "eu"); self.dw.ensure_dirs(r); self.dw.claim_port(r); self.dw.save_registry(r)
        return r


class Codes(Base):
    def test_code_is_checked_against_a_salted_hash_and_can_be_rotated(self):
        self.make("alice")
        code = self.dw.issue_code("alice")
        raw = Path(self.dw.REGISTRY).read_text()
        self.assertNotIn(code, raw)
        self.assertTrue(self.dw.check_code("alice", code))
        self.assertFalse(self.dw.check_code("alice", code + "x")); self.assertFalse(self.dw.check_code("alice", ""))
        new = self.dw.issue_code("alice")
        self.assertFalse(self.dw.check_code("alice", code)); self.assertTrue(self.dw.check_code("alice", new))

    def test_secrets_survive_saves_and_never_appear_in_listings(self):
        self.make("alice"); code = self.dw.issue_code("alice")
        self.dw.save_registry(self.dw.record("alice", "renamed", "eu"))            # a later save must not drop them
        self.assertTrue(self.dw.check_code("alice", code))
        rows = self.dw.list_records()
        self.assertTrue(rows[0]["access_code"])
        for k in ("code_hash", "code_salt", "runtime_token"):
            self.assertNotIn(k, rows[0])

    def test_container_gets_a_runtime_token_and_the_portal_sends_it(self):
        r = self.make("alice")
        rec = self.dw.get_record("alice")
        self.assertTrue(rec["runtime_token"])
        self.assertIn(f"INFOBLOX_DEMO_RUNTIME_TOKEN={rec['runtime_token']}", self.dw.docker_args(rec))
        self.assertEqual(self.dw.runtime_headers(r)["X-Infoblox-Demo-Runtime-Token"], rec["runtime_token"])


class ContainerToken(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_RUNTIME_TOKEN": "tok-not-real",
                                                "INFOBLOX_DEMO_RUNTIME_ID": "alice"}); self.env.start()
        sys.modules.pop("demo_web.app", None); self.app = importlib.import_module("demo_web.app")
        self.srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_container_api_refuses_calls_without_the_runtime_token(self):
        self.assertEqual(call(self.base + "/api/state")[0], 401)
        self.assertEqual(call(self.base + "/api/credentials", "POST", {"infoblox_api_key": "x"})[0], 401)
        self.assertIsNone(self.app._session_api_key)
        self.assertEqual(call(self.base + "/api/state", headers={"X-Infoblox-Demo-Runtime-Token": "wrong"})[0], 401)
        self.assertEqual(call(self.base + "/api/state", headers={"X-Infoblox-Demo-Runtime-Token": "tok-not-real"})[0], 200)


class WorkspaceManager(Base):
    def setUp(self):
        super().setUp()
        sys.modules.pop("workspace_web.app", None)
        self.wa = importlib.import_module("workspace_web.app")
        self.wa._installs.clear()
        self.p2 = [mock.patch.object(self.wa, "_run_install", lambda job: job.update(done=True)),
                   mock.patch.object(self.wa, "_proxy", lambda name, method, path, body=None, timeout=30, admin=False: (200, {"ok": True, "name": name}))]
        for p in self.p2: p.start()
        self.srv = self.wa.ThreadingHTTPServer(("127.0.0.1", 0), self.wa.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for p in self.p2: p.stop()
        super().tearDown()

    def install(self, name, code=None):
        return call(self.base + "/api/workspaces/install", "POST", {"workspace": name, "customer": "ACME", "realm": "eu"},
                    {"X-Infoblox-Demo-Code": code} if code else None)

    def test_new_workspace_returns_its_code_once(self):
        code, body = self.install("alice")
        self.assertEqual(code, 202); self.assertTrue(body["access_code"])
        st, poll = call(self.base + "/api/workspaces/alice/install", headers={"X-Infoblox-Demo-Code": body["access_code"]})
        self.assertEqual(st, 200); self.assertNotIn("access_code", poll)

    def test_another_se_cannot_take_over_reopen_or_list_a_workspace(self):
        _, body = self.install("alice"); alice = body["access_code"]
        st, err = self.install("alice")
        self.assertEqual(st, 403); self.assertIn("Enter its access code", err["error"])
        self.assertEqual(self.install("alice", "guess")[0], 403)
        for method, path in (("GET", "/api/workspaces/alice/state"), ("GET", "/api/workspaces/alice/insights"),
                             ("POST", "/api/workspaces/alice/credentials"), ("POST", "/api/workspaces/alice/run/deploy")):
            self.assertEqual(call(self.base + path, method, {} if method == "POST" else None)[0], 401, path)
        self.assertEqual(call(self.base + "/api/workspaces")[1]["workspaces"], [])
        self.install("bob")
        listed = call(self.base + "/api/workspaces", headers={"X-Infoblox-Demo-Codes": json.dumps({"alice": alice})})[1]["workspaces"]
        self.assertEqual([w["workspace"] for w in listed], ["alice"])
        self.assertNotIn("runtime_token", listed[0]); self.assertNotIn("code_hash", listed[0])
        st, data = call(self.base + "/api/workspaces/alice/state", headers={"X-Infoblox-Demo-Code": alice})
        self.assertEqual((st, data["name"]), (200, "alice"))
        self.assertEqual(self.install("alice", alice)[0], 202)                   # the owner can reopen it

    def test_legacy_workspace_needs_an_administrator_issued_code(self):
        self.make("legacy")
        st, err = self.install("legacy")
        self.assertEqual(st, 403); self.assertIn("demo-workspace issue-code legacy", err["error"])
        code = self.dw.issue_code("legacy")
        self.assertEqual(self.install("legacy", code)[0], 202)


if __name__ == "__main__":
    unittest.main()
