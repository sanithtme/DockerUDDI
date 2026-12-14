"""SE vs administrator access: the example IAM policies, the port-8787 SSM document, the service-account systemd
drop-ins, and `demo-workspace start` recreating an out-of-date container (no AWS, Docker or controller access)."""
from __future__ import annotations

import configparser
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DOC_NAME = "InfobloxDemoCenter-PortForward"


def load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def statements(policy, effect, action):
    out = []
    for s in policy["Statement"]:
        acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        if s["Effect"] == effect and action in acts:
            out.append(s)
    return out


def as_list(x):
    return x if isinstance(x, list) else [x]


class SsmDocument(unittest.TestCase):
    def test_remote_port_is_fixed_to_the_demo_center(self):
        d = load(f"deploy/ssm/{DOC_NAME}.json")
        self.assertEqual(d["sessionType"], "Port")
        self.assertEqual(d["properties"]["type"], "LocalPortForwarding")
        self.assertEqual(d["properties"]["portNumber"], "8787")
        self.assertNotIn("portNumber", d["parameters"])                    # the SE cannot pick another port
        self.assertEqual(set(d["parameters"]), {"localPortNumber"})


class SePolicy(unittest.TestCase):
    def setUp(self):
        self.p = load("docs/iam/se-ssm-policy.example.json")

    def test_start_session_only_with_the_port_forward_document(self):
        allows = statements(self.p, "Allow", "ssm:StartSession")
        self.assertEqual(len(allows), 1)
        res = as_list(allows[0]["Resource"])
        docs = [r for r in res if ":document/" in r]
        self.assertEqual(len(docs), 1); self.assertTrue(docs[0].endswith(f"document/{DOC_NAME}"))
        self.assertFalse(any("SessionManagerRunShell" in r or "AWS-Start" in r for r in res))
        self.assertEqual(allows[0]["Condition"]["BoolIfExists"]["ssm:SessionDocumentAccessCheck"], "true")

    def test_every_other_document_and_run_command_are_denied(self):
        denies = statements(self.p, "Deny", "ssm:StartSession")
        self.assertEqual(len(denies), 1)
        not_res = as_list(denies[0]["NotResource"])
        self.assertTrue(any(r.endswith(f"document/{DOC_NAME}") for r in not_res))
        self.assertTrue(any(":instance/" in r for r in not_res))
        self.assertTrue(statements(self.p, "Deny", "ssm:SendCommand"))


class AdminPolicy(unittest.TestCase):
    def test_shell_and_demo_center_on_the_controller(self):
        p = load("docs/iam/admin-ssm-policy.example.json")
        res = [r for s in statements(p, "Allow", "ssm:StartSession") for r in as_list(s["Resource"])]
        self.assertTrue(any(r.endswith("document/SSM-SessionManagerRunShell") for r in res))
        self.assertTrue(any(r.endswith(f"document/{DOC_NAME}") for r in res))


class ServiceAccountDropIns(unittest.TestCase):
    def read(self, name):
        c = configparser.ConfigParser(strict=False, interpolation=None)
        c.optionxform = str
        c.read_string((ROOT / "deploy/systemd/service-account" / name).read_text(encoding="utf-8"))
        return c["Service"]

    def test_portal_runs_as_the_service_account_from_its_checkout(self):
        s = self.read("portal.conf")
        self.assertEqual((s["User"], s["Group"]), ("infoblox-demo", "infoblox-demo"))
        self.assertEqual(s["WorkingDirectory"], "/opt/infoblox-demo/DockerUDDI")
        self.assertIn("/opt/infoblox-demo/venv/bin/demo-portal", s["ExecStart"])

    def test_execstart_overrides_reset_the_base_unit_first(self):
        # A drop-in adds to ExecStart unless it first clears it with an empty "ExecStart=" line.
        for name in ("portal.conf", "expiry.conf"):
            lines = [l.strip() for l in (ROOT / "deploy/systemd/service-account" / name).read_text(encoding="utf-8").splitlines()
                     if l.strip().startswith("ExecStart=")]
            self.assertEqual(lines[0], "ExecStart=", name); self.assertEqual(len(lines), 2, name)

    def test_expiry_report_runs_as_the_service_account(self):
        s = self.read("expiry.conf")
        self.assertEqual(s["User"], "infoblox-demo")
        self.assertIn("/opt/infoblox-demo/DockerUDDI/backend/src/demo_expiry.py", s["ExecStart"])

    def test_guide_uses_the_same_paths(self):
        guide = (ROOT / "docs/ACCESS_AND_PERMISSIONS.md").read_text(encoding="utf-8")
        for needle in ("/opt/infoblox-demo/DockerUDDI", "/opt/infoblox-demo/venv", DOC_NAME,
                       "deploy/systemd/service-account/portal.conf", "deploy/systemd/service-account/expiry.conf"):
            self.assertIn(needle, guide)


class StartRecreatesOutOfDateContainers(unittest.TestCase):
    def setUp(self):
        import demo_workspace as dw
        self.dw = dw
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(dw, "REGISTRY", Path(self.tmp.name) / "workspaces.json"); self.p.start()
        self.rec = {"workspace": "sanith", "container": "infoblox-demo-sanith", "customer": "ACME", "realm": "eu", "port": 18001}
        self.calls = []

    def tearDown(self):
        self.p.stop(); self.tmp.cleanup()

    def run_start(self, drift, busy=False, status="exited"):
        dw = self.dw
        fake_create = lambda name, customer='', build_if_missing=True, realm=None: (
            self.calls.append(("create", name, customer, build_if_missing, realm)) or {**self.rec})
        with mock.patch.object(dw, "get_record", lambda n: dict(self.rec)), \
             mock.patch.object(dw, "container_status", lambda r: status), \
             mock.patch.object(dw, "container_drift", lambda r: drift), \
             mock.patch.object(dw, "job_running", lambda r: busy), \
             mock.patch.object(dw, "create", fake_create), \
             mock.patch.object(dw, "wait_health", lambda r: {"ok": True}), \
             mock.patch.object(dw.subprocess, "run", lambda cmd, **kw: self.calls.append(("run", cmd[:2]))):
            return dw.start("sanith")

    def test_a_container_for_another_user_is_recreated_keeping_customer_and_realm(self):
        r = self.run_start(["user 1001:1001 (expected 991:991)"])
        self.assertEqual(self.calls, [("create", "sanith", "ACME", False, "eu")])
        self.assertEqual(r["recreated"], ["user 1001:1001 (expected 991:991)"])

    def test_an_up_to_date_container_is_only_started(self):
        r = self.run_start([])
        self.assertEqual(self.calls, [("run", ["docker", "start"])])
        self.assertNotIn("recreated", r)

    def test_a_running_job_is_never_interrupted(self):
        self.run_start(["built from an older image"], busy=True, status="running")
        self.assertEqual(self.calls, [("run", ["docker", "start"])])


if __name__ == "__main__":
    unittest.main()
