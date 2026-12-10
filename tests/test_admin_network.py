"""The shared AWS network (VPC, subnet, route table, VGW) is administrator-managed: an SE deploy never creates it
(no AWS or CSP calls)."""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

TOOL = Path(__file__).resolve().parents[1] / "backend" / "deployment" / "demo_tool.py"
try:
    import fcntl  # noqa: F401
    import botocore  # noqa: F401
    HAVE_ENGINE = True
except ImportError:  # pragma: no cover
    HAVE_ENGINE = False


@unittest.skipUnless(HAVE_ENGINE, "demo_tool requires fcntl/botocore (Linux runtime)")
class AdminManagedNetwork(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.cwd = os.getcwd(); os.chdir(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_API_KEY": "test-key-not-real"}); self.env.start()
        os.environ.pop("INFOBLOX_DEMO_ADMIN_BOOTSTRAP", None); os.environ.pop("INFOBLOX_DEMO_REGISTRY_DB", None)
        spec = importlib.util.spec_from_file_location("demo_tool_admin", TOOL)
        self.t = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.t)

    def tearDown(self):
        self.env.stop(); os.chdir(self.cwd); self.tmp.cleanup()

    def test_deploy_refuses_to_create_a_missing_shared_network(self):
        Path("config.yaml").write_text("platform: {aws_region: eu-north-1}\ninfoblox: {realm: stage, service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n")
        p = object.__new__(self.t.Platform)
        calls = []
        p.shared = lambda dry=False: calls.append(dry) or {"vpc_id": "<new-shared-vpc>", "subnet_id": "<new-shared-subnet>", "route_table_ids": ["<new-shared-rt>"]}
        self.t.Platform = lambda cfg, vpn: p
        self.t.CSP = lambda *a, **kw: self.fail("no Infoblox call when the shared network is missing")
        with self.assertRaisesRegex(RuntimeError, "shared AWS network is missing .*administrator"):
            self.t.deploy(types.SimpleNamespace(new=True, deployment_id=None, dry_run=False, config="config.yaml"))
        self.assertEqual(calls, [True])                                         # probed read-only, never created

    def test_missing_vgw_is_not_created_without_admin_bootstrap(self):
        ec2 = types.SimpleNamespace(describe_vpn_gateways=lambda **kw: {"VpnGateways": []},
                                    create_vpn_gateway=lambda **kw: self.fail("must not create the shared VGW"))
        aw = self.t.AWS(types.SimpleNamespace(ec2=ec2, region="eu-north-1"), {}, {"vpc_id": "vpc-1"})
        with self.assertRaisesRegex(RuntimeError, "No managed VGW"):
            aw.vgw(False)
        self.assertEqual(aw.vgw(True), "<new-vgw>")


class PolicyExamples(unittest.TestCase):
    def test_examples_are_valid_and_scope_destructive_actions(self):
        d = Path(__file__).resolve().parents[1] / "docs" / "iam"
        for f in d.glob("*.json"):
            doc = json.loads(f.read_text())
            self.assertTrue(doc["Statement"], f"{f.name}: IAM rejects an empty statement list")
        ctrl = json.loads((d / "controller-role-policy.example.json").read_text())
        actions = {a for s in ctrl["Statement"] for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
        self.assertFalse(actions & {"ec2:CreateVpc", "ec2:CreateVpnGateway", "ec2:AttachVpnGateway"}, "shared network is admin bootstrap only")
        for a in ("ec2:TerminateInstances", "ec2:DeleteSecurityGroup", "ec2:DeleteVpnConnection", "ec2:DeleteCustomerGateway"):
            self.assertIn(a, actions)
        for s in ctrl["Statement"]:                                             # every delete/terminate is tag-scoped
            acts = [s["Action"]] if isinstance(s["Action"], str) else s["Action"]
            if any(x.startswith(("ec2:Delete", "ec2:Terminate")) for x in acts):
                self.assertEqual(s["Condition"]["StringEquals"]["ec2:ResourceTag/ManagedBy"], "Infoblox-Sales-Demo", s["Sid"])


if __name__ == "__main__":
    unittest.main()
