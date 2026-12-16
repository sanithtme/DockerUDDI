"""Workspace labelled from the API key's Infoblox account (GET /api/atcfw/v1/account) and the per-SE workspace
inventory. No network: the account lookup uses a fake session, the servers run on loopback."""
from __future__ import annotations

import importlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import demo_account
from test_access_codes import Base, call

KEY = "0123456789abcdef" * 4


class FakeResp:
    def __init__(self, code, body=None, bad_json=False):
        self.status_code = code; self._body = body; self._bad = bad_json

    def json(self):
        if self._bad: raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, resp=None, exc=None):
        self.resp = resp; self.exc = exc; self.calls = []

    def get(self, url, **kw):
        self.calls.append((url, kw))
        if self.exc: raise self.exc
        return self.resp


class Parse(unittest.TestCase):
    def test_accepts_the_usual_shapes(self):
        self.assertEqual(demo_account.parse({"result": {"id": "123", "name": "ACME Bank"}}), {"name": "ACME Bank", "id": "123"})
        self.assertEqual(demo_account.parse({"results": [{"account_id": 9, "account_name": "Globex"}]}), {"name": "Globex", "id": "9"})
        self.assertEqual(demo_account.parse({"name": "Initech", "csp_id": "42"}), {"name": "Initech", "id": "42"})
        self.assertEqual(demo_account.parse({"result": {"id": "7"}}), {"name": "", "id": "7"})

    def test_nothing_usable_gives_none(self):
        for body in (None, [], {}, {"results": [{"name": "a"}, {"name": "b"}]}, {"result": {"name": {"x": 1}}}, "text"):
            self.assertIsNone(demo_account.parse(body), body)

    def test_control_characters_and_length_are_cut(self):
        a = demo_account.parse({"name": "Evil\x1b[31m" + "x" * 300, "id": "1"})
        self.assertNotIn("\x1b", a["name"]); self.assertLessEqual(len(a["name"]), 120)


class Fetch(unittest.TestCase):
    def test_calls_the_account_endpoint_on_the_workspace_portal_without_redirects(self):
        s = FakeSession(FakeResp(200, {"result": {"id": "1", "name": "ACME"}}))
        self.assertEqual(demo_account.fetch("https://csp.eu.infoblox.com/", KEY, session=s), {"name": "ACME", "id": "1"})
        url, kw = s.calls[0]
        self.assertEqual(url, "https://csp.eu.infoblox.com/api/atcfw/v1/account")
        self.assertEqual(kw["headers"]["Authorization"], f"Token {KEY}"); self.assertFalse(kw["allow_redirects"])

    def test_errors_are_classified_and_never_carry_the_key_or_body(self):
        cases = [(FakeResp(401, {"error": KEY}), "unauthorized"), (FakeResp(403, {"secret": "s"}), "forbidden"),
                 (FakeResp(500, {"trace": KEY}), "unavailable"), (FakeResp(302), "unavailable"),
                 (FakeResp(200, bad_json=True), "unavailable"), (FakeResp(200, {"result": {}}), "unavailable")]
        for resp, kind in cases:
            with self.assertRaises(demo_account.AccountError) as cm:
                demo_account.fetch("https://csp.infoblox.com", KEY, session=FakeSession(resp))
            self.assertEqual(cm.exception.kind, kind); self.assertNotIn(KEY, str(cm.exception)); self.assertNotIn("secret", str(cm.exception))
        with self.assertRaises(demo_account.AccountError) as cm:
            demo_account.fetch("https://csp.infoblox.com", KEY, session=FakeSession(exc=ConnectionError(f"boom {KEY}")))
        self.assertEqual(cm.exception.kind, "unavailable"); self.assertNotIn(KEY, str(cm.exception))
        with self.assertRaises(demo_account.AccountError):
            demo_account.fetch(None, KEY, session=FakeSession(FakeResp(200, {"name": "x"})))

    def test_save_and_load_keep_name_and_id_only(self):
        with tempfile.TemporaryDirectory() as t:
            demo_account.save(t, {"name": "ACME", "id": "1", "token": "nope"})
            p = Path(t) / "account.json"
            self.assertNotIn("nope", p.read_text())
            if os.name == "posix": self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertEqual(demo_account.load(t)["name"], "ACME")
            p.write_text("{broken"); self.assertIsNone(demo_account.load(t))
        self.assertEqual(demo_account.label({"name": "", "id": "5"}), "5"); self.assertEqual(demo_account.label(None), "")


class Credentials(unittest.TestCase):
    """POST /api/credentials in the workspace container labels the workspace with the key's account."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"; self.ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(self.ws), "INFOBLOX_DEMO_RUNTIME_ID": "sanith"})
        self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.pv = mock.patch.object(self.app, "_portal_view", lambda cfg=None: {"url": "https://csp.infoblox.com"}); self.pv.start()
        self.srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.pv.stop()
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def post(self):
        return call(self.base + "/api/credentials", "POST", {"infoblox_api_key": KEY})

    def test_account_is_returned_saved_and_shown_in_state(self):
        with mock.patch.object(demo_account, "fetch", lambda url, key: {"name": "ACME Bank", "id": "1001"}):
            code, body = self.post()
        self.assertEqual((code, body["configured"], body["account"]["name"]), (200, True, "ACME Bank"))
        self.assertEqual(self.app._session_api_key, KEY)
        self.assertEqual(json.loads((self.ws / "account.json").read_text())["id"], "1001")
        self.assertNotIn(KEY, (self.ws / "account.json").read_text())
        _, st = call(self.base + "/api/state"); self.assertEqual(st["account"]["name"], "ACME Bank")
        _, h = call(self.base + "/api/health"); self.assertEqual(h["account"]["id"], "1001")

    def test_wrong_key_is_refused(self):
        def bad(url, key): raise demo_account.AccountError("unauthorized", "The portal did not accept the API key (HTTP 401)")
        with mock.patch.object(demo_account, "fetch", bad):
            code, body = self.post()
        self.assertEqual(code, 401); self.assertIn("HTTP 401", body["error"]); self.assertIsNone(self.app._session_api_key)
        self.assertFalse((self.ws / "account.json").exists())

    def test_forbidden_or_unreachable_lookup_keeps_the_key_with_a_warning(self):
        for kind in ("forbidden", "unavailable"):
            def fail(url, key, kind=kind): raise demo_account.AccountError(kind, f"lookup {kind}")
            with mock.patch.object(demo_account, "fetch", fail):
                code, body = self.post()
            self.assertEqual((code, body["configured"], body["account"]), (200, True, None))
            self.assertIn(f"lookup {kind}", body["warning"]); self.app._session_api_key = None


def checkpoint(ws, dep, phase, created, **extra):
    d = Path(ws) / "deployment" / "deployment-state"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{dep}.json").write_text(json.dumps({"deployment_id": dep, "phase": phase, "created_at": created,
                                               "psk": "never-shown", "vpn_connection_ids": ["vpn-1"], **extra}))


def iso(t): return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Inventory(Base):
    def test_inventory_shows_account_phase_and_expiry_without_secrets(self):
        r = self.make("alice"); now = time.time()
        demo_account.save(r["path"], {"name": "ACME Bank", "id": "1001"})
        checkpoint(r["path"], "demo-1", "ready", iso(now - 29.5 * 86400), service_location="AWS Europe (Frankfurt)")
        checkpoint(r["path"], "demo-0", "cleaned", iso(now - 20 * 86400))
        inv = self.dw.inventory(self.dw.registered("alice"), now)
        self.assertEqual(inv["account_label"], "ACME Bank")
        self.assertEqual([d["deployment_id"] for d in inv["deployments"]], ["demo-1"])
        d = inv["deployments"][0]
        self.assertEqual((d["phase"], d["expiry"], d["service_location"]), ("ready", "due-soon", "AWS Europe (Frankfurt)"))
        self.assertAlmostEqual(d["hours_left"], 12.0, delta=0.2)
        self.assertNotIn("never-shown", json.dumps(inv)); self.assertNotIn("vpn-1", json.dumps(inv))

    def test_label_falls_back_to_registry_account_then_typed_label(self):
        self.make("bob")
        self.assertEqual(self.dw.inventory(self.dw.registered("bob"))["account_label"], "bob demo")
        self.dw.set_account("bob", {"name": "Globex", "id": "7", "extra": "x"})
        reg = self.dw.registered("bob")
        self.assertEqual(reg["account"], {"name": "Globex", "id": "7", "checked_at": ""})
        self.assertEqual(self.dw.inventory(reg)["account_label"], "Globex")
        self.dw.set_account("bob", {"name": "", "id": ""}); self.assertEqual(self.dw.registered("bob")["account"]["name"], "Globex")
        self.dw.set_account("nobody", {"name": "x"})   # unknown workspace: ignored

    def test_list_records_carries_inventory_and_survives_unreadable_checkpoints(self):
        r = self.make("carol")
        d = Path(r["path"]) / "deployment" / "deployment-state"; d.mkdir(parents=True)
        (d / "demo-x.json").write_text("{broken")
        row = next(x for x in self.dw.list_records() if x["workspace"] == "carol")
        self.assertEqual(row["deployments"], [{"deployment_id": "demo-x", "phase": "unreadable"}])
        self.assertNotIn("runtime_token", row)


class ManagerInventory(Base):
    """The Workspace Manager lists only this SE's workspaces, each with its account, and records the account when
    the key is validated through it."""
    def setUp(self):
        super().setUp()
        sys.modules.pop("workspace_web.app", None)
        self.wa = importlib.import_module("workspace_web.app")
        self.wa._installs.clear()
        self.p2 = [mock.patch.object(self.wa, "_run_install", lambda job: job.update(done=True)),
                   mock.patch.object(self.wa, "_proxy", lambda name, method, path, body=None, timeout=30, admin=False:
                                     (200, {"configured": True, "account": {"name": f"{name} account", "id": "1"}}))]
        for p in self.p2: p.start()
        self.srv = self.wa.ThreadingHTTPServer(("127.0.0.1", 0), self.wa.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for p in self.p2: p.stop()
        super().tearDown()

    def install(self, name):
        st, body = call(self.base + "/api/workspaces/install", "POST", {"workspace": name, "realm": "eu"})
        self.assertEqual(st, 202, body); return body["access_code"]

    def test_install_needs_no_customer_and_inventory_lists_own_accounts(self):
        a = self.install("poc-acme"); b = self.install("poc-globex"); self.install("someone-else")
        for name, code in (("poc-acme", a), ("poc-globex", b)):
            st, _ = call(self.base + f"/api/workspaces/{name}/credentials", "POST", {"infoblox_api_key": KEY}, {"X-Infoblox-Demo-Code": code})
            self.assertEqual(st, 200)
        st, body = call(self.base + "/api/workspaces", headers={"X-Infoblox-Demo-Codes": json.dumps({"poc-acme": a, "poc-globex": b})})
        self.assertEqual(st, 200)
        rows = {r["workspace"]: r for r in body["workspaces"]}
        self.assertEqual(set(rows), {"poc-acme", "poc-globex"})
        self.assertEqual(rows["poc-acme"]["account_label"], "poc-acme account")
        self.assertEqual(rows["poc-globex"]["deployments"], [])

    def test_label_is_optional_but_bounded(self):
        st, body = call(self.base + "/api/workspaces/install", "POST", {"workspace": "long", "customer": "x" * 81, "realm": "eu"})
        self.assertEqual(st, 400); self.assertIn("80", body["error"])


class Connect(Base):
    """Step 1 takes only the API key and realm: the key's account names the workspace, the key reaches the container
    after setup and is never kept afterwards."""
    def setUp(self):
        super().setUp()
        sys.modules.pop("workspace_web.app", None)
        self.wa = importlib.import_module("workspace_web.app")
        self.wa._installs.clear(); self.wa._pending_keys.clear()
        self.proxied = []
        def proxy(name, method, path, body=None, timeout=30, admin=False):
            self.proxied.append((name, path, body)); return 200, {"configured": True, "account": {"name": "ACME Bank", "id": "acct-4F2A9C"}}
        self.runs = []
        self.p2 = [mock.patch.object(self.wa, "_proxy", proxy),
                   mock.patch.object(self.wa, "_run_install", lambda job: self.runs.append(job)),
                   mock.patch.object(demo_account, "fetch", lambda url, key: self.fetch(url, key))]
        for p in self.p2: p.start()
        self.fetch = lambda url, key: {"name": "ACME Bank", "id": "acct-4F2A9C"}
        self.srv = self.wa.ThreadingHTTPServer(("127.0.0.1", 0), self.wa.H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for p in self.p2: p.stop()
        super().tearDown()

    def connect(self, body, headers=None):
        return call(self.base + "/api/workspaces/connect", "POST", body, headers)

    def test_name_comes_from_the_account(self):
        self.assertEqual(self.wa.workspace_name_for({"name": "ACME Bank, Inc.", "id": "acct-4F2A9C"}), "acme-bank-inc-4f2a9c")
        self.assertEqual(self.wa.workspace_name_for({"name": "", "id": "77"}), "account-77")
        self.assertEqual(len(self.wa.workspace_name_for({"name": "x" * 200, "id": "1" * 40})), 39)

    def test_new_account_installs_its_workspace_and_hands_the_key_over_once(self):
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"})
        self.assertEqual(st, 202, body)
        self.assertEqual((body["workspace"], body["account"]["name"]), ("acme-bank-4f2a9c", "ACME Bank"))
        self.assertTrue(body["access_code"]); self.assertNotIn(KEY, json.dumps(body))
        job = self.runs[0]
        self.assertEqual(job["steps"][-1]["key"], "apikey"); self.assertEqual(job["customer"], "ACME Bank")
        self.assertNotIn(KEY, json.dumps({k: v for k, v in job.items() if k != "thread"}, default=str))
        self.assertEqual(self.wa._pending_keys, {"acme-bank-4f2a9c": KEY})
        reg = self.dw.registered("acme-bank-4f2a9c")
        self.assertEqual((reg["realm"], reg["account"]["name"]), ("eu", "ACME Bank")); self.assertNotIn(KEY, Path(self.dw.REGISTRY).read_text())

    def test_installer_passes_the_key_after_setup_and_forgets_it(self):
        self.p2[1].stop()   # use the real runner with every outside call faked
        try:
            ok = mock.Mock(returncode=0, stdout="25.0\n", stderr="")
            with mock.patch.object(self.wa.subprocess, "run", return_value=ok), \
                 mock.patch.object(self.dw, "image_current", lambda: True), mock.patch.object(self.dw, "source_fingerprint", lambda: "x"), \
                 mock.patch.object(self.dw, "wait_health", lambda r: {"se_identity": "1001"}), \
                 mock.patch.object(self.dw, "container_drift", lambda r: []), \
                 mock.patch.object(self.wa, "get_record", lambda n: self.dw.registered(n)):
                st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"})
                self.assertEqual(st, 202, body)
                for _ in range(100):
                    if self.wa._installs[body["workspace"]]["done"]: break
                    time.sleep(0.05)
        finally:
            self.p2[1].start()
        job = self.wa._installs[body["workspace"]]
        self.assertIsNone(job["error"]); self.assertEqual(job["steps"][-1]["status"], "ok")
        self.assertIn(("acme-bank-4f2a9c", "/api/credentials", {"infoblox_api_key": KEY}), self.proxied)
        self.assertEqual(self.wa._pending_keys, {})
        self.assertNotIn(KEY, json.dumps(job["log"]))

    def test_running_workspace_is_reopened_with_its_code_from_the_browser(self):
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"}); code = body["access_code"]
        self.wa._installs.clear(); self.wa._pending_keys.clear(); self.proxied.clear()
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"}, {"X-Infoblox-Demo-Codes": json.dumps({"acme-bank-4f2a9c": code})})
        self.assertEqual((st, body["opened"], body["workspace"]), (200, True, "acme-bank-4f2a9c"))
        self.assertEqual(self.proxied, [("acme-bank-4f2a9c", "/api/credentials", {"infoblox_api_key": KEY})])

    def test_another_browser_without_the_code_is_refused(self):
        self.connect({"infoblox_api_key": KEY, "realm": "eu"})
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"})
        self.assertEqual(st, 403); self.assertIn("access code", body["error"])
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu", "workspace": "acme-second"})
        self.assertEqual(st, 202)

    def test_bad_inputs(self):
        def unauthorized(url, key): raise demo_account.AccountError("unauthorized", "The portal did not accept the API key (HTTP 401)")
        def forbidden(url, key): raise demo_account.AccountError("forbidden", "HTTP 403")
        self.assertEqual(self.connect({"infoblox_api_key": "", "realm": "eu"})[0], 400)
        self.assertEqual(self.connect({"infoblox_api_key": KEY})[0], 400)
        self.assertEqual(self.connect({"infoblox_api_key": KEY, "realm": "mars"})[0], 400)
        self.fetch = unauthorized
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "au"})
        self.assertEqual(st, 401); self.assertIn("Sydney", body["error"]); self.assertNotIn(KEY, body["error"])
        self.fetch = forbidden
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"})
        self.assertEqual(st, 400); self.assertIn("Workspace name", body["error"])
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu", "workspace": "manual"})
        self.assertEqual((st, body["workspace"], body["account"]), (202, "manual", None))

    def test_realm_of_an_existing_workspace_is_kept(self):
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "eu"}); code = body["access_code"]
        self.wa._installs.clear()
        st, body = self.connect({"infoblox_api_key": KEY, "realm": "us"}, {"X-Infoblox-Demo-Codes": json.dumps({"acme-bank-4f2a9c": code})})
        self.assertEqual(st, 400); self.assertIn("EU", body["error"])


if __name__ == "__main__":
    unittest.main()
