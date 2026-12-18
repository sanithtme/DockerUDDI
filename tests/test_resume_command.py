"""`demo resume` and the GUI Resume gate (observed live 2026-12-18: a bgp-attention deployment could not be resumed
from the GUI because a check that only matters for new deployments failed)."""
import argparse
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_deployment_lifecycle import ToolCase

DEP = "demo-20261218-073625-860e2e"
OTHER = "demo-20261201-000000-aaaaaa"


class ResumeCommand(ToolCase):
    def tearDown(self):
        os.environ.pop("INFOBLOX_API_KEY", None)
        super().tearDown()

    def run_resume(self, depid=None):
        seen = {}
        self.t.deploy = lambda a: seen.update(id=a.deployment_id, new=a.new, dry=a.dry_run)
        self.t.resume(argparse.Namespace(deployment_id=depid, new=True, dry_run=True))
        return seen

    def test_resumes_the_single_active_deployment(self):
        self.state(DEP, "bgp-attention")
        self.state(OTHER, "cleaned")
        self.assertEqual(self.run_resume(), {"id": DEP, "new": False, "dry": False})

    def test_explicit_id_must_be_active(self):
        self.state(DEP, "bgp-attention"); self.state(OTHER, "cleaned")
        self.assertEqual(self.run_resume(DEP)["id"], DEP)
        with self.assertRaisesRegex(RuntimeError, "is cleaned"):
            self.run_resume(OTHER)
        with self.assertRaisesRegex(RuntimeError, "not recorded"):
            self.run_resume("demo-20261111-111111-bbbbbb")

    def test_nothing_to_resume_never_plans_or_creates(self):
        self.plan(DEP)                              # a saved plan is not a deployment to resume
        with self.assertRaisesRegex(RuntimeError, "No deployment to resume"):
            self.run_resume()

    def test_ambiguous_records_are_refused(self):
        self.state(DEP, "bgp-attention"); self.state(OTHER, "csp-ready")
        with self.assertRaisesRegex(RuntimeError, "Multiple active deployments"):
            self.run_resume()


class Dispatch(unittest.TestCase):
    def test_launcher_routes_resume_to_the_engine(self):
        launcher = importlib.import_module("demo_launcher")
        self.assertIn("resume", launcher.DEPLOY_COMMANDS)

    def test_unified_demo_forwards_resume(self):
        ud = importlib.import_module("unified_demo")
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.yaml"; cfg.write_text("infoblox: {}\n")
            calls = []
            with mock.patch.object(ud, "deploy_cmd", lambda c, rest: calls.append(rest) or 3), \
                 mock.patch.object(sys, "argv", ["demo", "--config", str(cfg), "resume", "--deployment-id", DEP]):
                self.assertEqual(ud.main(), 3)
        self.assertEqual(calls, [["resume", "--deployment-id", DEP]])


class WebGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "us"}); self.env.start()
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def gate(self, *failed):
        return {"deployment_ready": not failed,
                "checks": [{"name": n, "scope": "deployment", "state": "fail"} for n in failed]
                + [{"name": "Infoblox authentication", "scope": "deployment", "state": "pass"}]}

    def test_new_deployment_checks_do_not_block_resume(self):
        g = self.gate("VPN connections on the shared VGW", "Free service networks and tunnel ranges", "VPN and customer gateway quotas")
        self.assertEqual(self.app.resume_blockers(g), [])

    def test_real_blockers_still_block_resume(self):
        g = self.gate("VPN connections on the shared VGW", "Infoblox API (NIOS-XaaS endpoints)")
        self.assertEqual([c["name"] for c in self.app.resume_blockers(g)], ["Infoblox API (NIOS-XaaS endpoints)"])

    def test_frontend_mirrors_the_list(self):
        js = (Path(__file__).resolve().parents[1] / "frontend/static/app.js").read_text(encoding="utf-8")
        for name in self.app.RESUME_NOT_REQUIRED:
            self.assertIn(f"'{name}'", js)
        self.assertIn("deploy({ resume: true }", js)


if __name__ == "__main__":
    unittest.main()
