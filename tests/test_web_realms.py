"""Realm handling in the workspace portal, the in-container web backend and the launcher (no Docker/AWS/CSP calls)."""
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

import yaml

TEMPLATE = Path(__file__).resolve().parents[1] / "config" / "unified.example.yaml"


class WorkspaceRealm(unittest.TestCase):
    def setUp(self):
        import demo_workspace
        self.dw = demo_workspace

    def test_new_workspace_requires_a_valid_realm(self):
        with self.assertRaisesRegex(ValueError, "Select the Infoblox realm"):
            self.dw.resolve_realm("sanith", None, None)
        with self.assertRaisesRegex(ValueError, "Unknown Infoblox realm"):
            self.dw.resolve_realm("sanith", "apac", None)
        self.assertEqual(self.dw.resolve_realm("sanith", "au", None), "au")

    def test_existing_workspace_keeps_its_realm(self):
        self.assertEqual(self.dw.resolve_realm("sanith", None, {"realm": "eu"}), "eu")
        self.assertEqual(self.dw.resolve_realm("sanith", "eu", {"realm": "eu"}), "eu")
        with self.assertRaisesRegex(ValueError, "cannot be switched"):
            self.dw.resolve_realm("sanith", "stage", {"realm": "eu"})

    def test_legacy_workspace_is_not_pinned(self):
        self.assertIsNone(self.dw.resolve_realm("old", "eu", {"workspace": "old"}))

    def test_container_is_pinned_to_the_realm(self):
        args = self.dw.docker_args(self.dw.record("sanith", "ACME", "stage"))
        self.assertIn("INFOBLOX_DEMO_REALM=stage", args)
        self.assertLess(args.index("INFOBLOX_DEMO_REALM=stage"), args.index(self.dw.IMAGE))
        legacy = self.dw.docker_args(self.dw.record("old", "ACME"))
        self.assertFalse(any(a.startswith("INFOBLOX_DEMO_REALM=") for a in legacy))


class WebBackend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir(mode=0o700)
        self.env = {k: os.environ.get(k) for k in ("INFOBLOX_DEMO_WORKSPACE", "INFOBLOX_DEMO_REALM")}
        os.environ["INFOBLOX_DEMO_WORKSPACE"] = str(self.ws)
        os.environ.pop("INFOBLOX_DEMO_REALM", None)
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")

    def tearDown(self):
        for k, v in self.env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        sys.modules.pop("demo_web.app", None)
        self.tmp.cleanup()

    def write_cfg(self, **infoblox):
        cfg = yaml.safe_load(TEMPLATE.read_text())
        cfg["infoblox"].pop("realm", None)
        cfg["infoblox"].update(infoblox)
        (self.ws / "config.yaml").write_text(yaml.safe_dump(cfg))

    def cfg(self):
        return yaml.safe_load((self.ws / "config.yaml").read_text())

    def test_realm_is_derived_from_legacy_base_url(self):
        self.write_cfg(base_url="https://csp.eu.infoblox.com")
        view = self.app.get_config_view()
        self.assertEqual(view["values"]["infoblox.realm"], "eu")
        self.assertEqual(view["portal"]["url"], "https://csp.eu.infoblox.com")

    def test_saving_realm_sets_canonical_portal_url(self):
        self.write_cfg(base_url="https://csp.infoblox.com")
        self.app.save_config({"infoblox.realm": "au"})
        inf = self.cfg()["infoblox"]
        self.assertEqual((inf["realm"], inf["base_url"]), ("au", "https://csp.au.infoblox.com"))
        with self.assertRaisesRegex(ValueError, "must be one of"):
            self.app.save_config({"infoblox.realm": "mars"})
        with self.assertRaisesRegex(ValueError, "not an editable parameter"):
            self.app.save_config({"infoblox.base_url": "https://evil.example"})

    def test_pinned_realm_cannot_be_changed(self):
        os.environ["INFOBLOX_DEMO_REALM"] = "eu"
        self.write_cfg(realm="eu", base_url="https://csp.eu.infoblox.com")
        self.assertEqual(self.app.get_config_view()["realm_pinned"], "eu")
        with self.assertRaisesRegex(ValueError, "fixed to EU"):
            self.app.save_config({"infoblox.realm": "us"})
        self.app.save_config({"infoblox.realm": "eu", "services.dns_enabled": False})  # unchanged realm is fine
        self.assertFalse(self.cfg()["services"]["dns_enabled"])

    def test_realm_locked_while_a_deployment_is_active(self):
        self.write_cfg(realm="us", base_url="https://csp.infoblox.com")
        d = self.ws / "deployment" / "deployment-state"; d.mkdir(parents=True)
        (d / "demo-1.json").write_text(json.dumps({"deployment_id": "demo-1", "phase": "bgp-attention"}))
        with self.assertRaisesRegex(ValueError, "locked while deployment demo-1"):
            self.app.save_config({"infoblox.realm": "stage"})

    def test_pinned_runtime_reports_its_portal_before_setup(self):
        os.environ["INFOBLOX_DEMO_REALM"] = "stage"   # no config.yaml yet (portal container just started)
        view = self.app._portal_view()
        self.assertEqual((view["url"], view["pinned"], view["error"]), ("https://stage.csp.infoblox.com", "stage", None))

    def test_mismatched_runtime_shows_portal_error(self):
        os.environ["INFOBLOX_DEMO_REALM"] = "stage"
        self.write_cfg(realm="us", base_url="https://csp.infoblox.com")
        self.assertIn("Runtime realm mismatch", self.app._portal_view()["error"])

    def test_cleanup_is_refused_by_the_server(self):
        self.write_cfg(realm="us", base_url="https://csp.infoblox.com")
        srv = self.app.ThreadingHTTPServer(("127.0.0.1", 0), self.app.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            req = urllib.request.Request(base + "/api/run/cleanup", data=b'{"confirm_deployment_id":"demo-1"}',
                                         headers={"Content-Type": "application/json", "X-Infoblox-Demo": "1"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 409)
            self.assertIn("Cleanup is disabled", json.loads(cm.exception.read())["error"])
            state = json.loads(urllib.request.urlopen(base + "/api/state", timeout=5).read())
            self.assertFalse(state["cleanup_enabled"])
            self.assertEqual(state["portal"]["realm"], "us")
            health = json.loads(urllib.request.urlopen(base + "/api/health", timeout=5).read())
            self.assertEqual([r["realm"] for r in health["realms"]], ["us", "eu", "au", "stage"])
        finally:
            srv.shutdown(); srv.server_close()


class LauncherSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        self.env = {k: os.environ.get(k) for k in ("INFOBLOX_DEMO_WORKSPACE", "INFOBLOX_DEMO_REALM")}
        os.environ["INFOBLOX_DEMO_WORKSPACE"] = str(self.ws)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        sys.modules.pop("demo_launcher", None)
        self.tmp.cleanup()

    def launcher(self):
        sys.modules.pop("demo_launcher", None)
        return importlib.import_module("demo_launcher")

    def test_first_setup_writes_the_pinned_realm(self):
        os.environ["INFOBLOX_DEMO_REALM"] = "stage"
        self.assertEqual(self.launcher()._init_workspace(), 0)
        inf = yaml.safe_load((self.ws / "config.yaml").read_text())["infoblox"]
        self.assertEqual((inf["realm"], inf["base_url"]), ("stage", "https://stage.csp.infoblox.com"))

    def test_web_command_reaches_the_web_cli(self):
        # Regression: "demo web ..." used to fall through to the telemetry CLI ("invalid choice: 'web'"),
        # so neither "demo web start" nor portal containers ("demo web foreground") could start the UI.
        m = self.launcher()
        seen = []
        m._web_cli = lambda args: seen.append(args) or 0
        saved, sys.argv = sys.argv, ["demo", "web", "start", "--port", "18787"]
        try: self.assertEqual(m.main(), 0)
        finally: sys.argv = saved
        self.assertEqual(seen, [["start", "--port", "18787"]])

    def test_existing_config_for_another_portal_is_refused_not_rewritten(self):
        os.environ.pop("INFOBLOX_DEMO_REALM", None)
        self.launcher()._init_workspace()                       # US config from the template
        os.environ["INFOBLOX_DEMO_REALM"] = "eu"
        with self.assertRaisesRegex(RuntimeError, "installed for EU"):
            self.launcher()._init_workspace()
        self.assertEqual(yaml.safe_load((self.ws / "config.yaml").read_text())["infoblox"]["base_url"], "https://csp.infoblox.com")


if __name__ == "__main__":
    unittest.main()
