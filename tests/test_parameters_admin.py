"""Deployment parameters an SE may and may not change (no AWS, CSP or network calls).

AWS-side values (region, VPC and pool CIDRs, ASNs, client instance type) are fixed by the shared environment and only
the controller administrator may change them. The NIOS-XaaS service location is chosen per realm from the
administrator's list, never defaulted to Frankfurt for every realm, and stays locked while a deployment still owns
cloud resources."""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

import demo_locations

ROOT = Path(__file__).resolve().parents[1]


class Locations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "locs.yaml"
        self.f.write_text("us: [AWS Europe (Frankfurt)]\neu: []\nstage: [AWS US East (N. Virginia)]\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_listed_realm_accepts_only_listed_names(self):
        self.assertEqual(demo_locations.check("stage", "AWS US East (N. Virginia)", self.f), "AWS US East (N. Virginia)")
        with self.assertRaisesRegex(ValueError, "not in the administrator's list"):
            demo_locations.check("stage", "AWS Europe (Frankfurt)", self.f)

    def test_unlisted_realm_accepts_any_name(self):
        self.assertEqual(demo_locations.check("eu", "AWS Europe (Ireland)", self.f), "AWS Europe (Ireland)")
        self.assertEqual(demo_locations.check("au", "x", self.f), "x")
        with self.assertRaises(ValueError):
            demo_locations.check("eu", " ", self.f)

    def test_default_never_frankfurt_for_every_realm(self):
        self.assertEqual(demo_locations.default("stage", "AWS Europe (Frankfurt)", self.f), "AWS US East (N. Virginia)")
        self.assertEqual(demo_locations.default("us", "AWS Europe (Frankfurt)", self.f), "AWS Europe (Frankfurt)")
        self.assertEqual(demo_locations.default("eu", "AWS Europe (Frankfurt)", self.f), "AWS Europe (Frankfurt)")

    def test_shipped_list_is_valid(self):
        data = demo_locations.load(ROOT / "config" / "service_locations.yaml")
        self.assertEqual(set(data), {"us", "eu", "au", "stage"})
        for refused in ("AWS Europe (Frankfurt)", "AWS US East (N. Virginia)"):   # observed: Stage refused both
            self.assertNotIn(refused, data["stage"])
        # The first name is the default for a new workspace: the observed one for US, the nearest PoP elsewhere.
        self.assertEqual(data["us"][0], "AWS Europe (Frankfurt)")
        self.assertEqual(data["eu"][0], "AWS Europe (London)")
        self.assertEqual(data["au"][0], "AWS Asia Pacific (Sydney)")
        for realm in ("us", "eu", "au"):
            self.assertEqual(len(data[realm]), len(set(data[realm])), realm)
            self.assertIn("AWS US East (N. Virginia)", data[realm])
            self.assertFalse([n for n in data[realm] if n.startswith("GCP")], realm)   # AWS Cloud VPN only until tested


class Parameters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"; (self.ws / "deployment" / "deployment-state").mkdir(parents=True)
        os.chmod(self.ws, 0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(self.ws), "INFOBLOX_DEMO_REALM": "stage"}); self.env.start()
        os.environ.pop("INFOBLOX_DEMO_ADMIN_EDIT", None)
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app")
        self.app.save_config({})                                     # create config.yaml from the template for Stage

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def cfg(self):
        return yaml.safe_load((self.ws / "config.yaml").read_text())

    def test_fresh_stage_config_uses_the_stage_location(self):
        self.assertEqual(self.cfg()["infoblox"]["service_location"], "AWS US East (N. Virginia)")
        view = self.app.get_config_view()
        self.assertEqual(view["locations"], ["AWS US East (N. Virginia)"]); self.assertTrue(view["location_validated"])

    def test_aws_side_values_are_administrator_managed(self):
        for key, value in (("platform.aws_region", "us-east-1"), ("vpn.aws_bgp_asn", 64600), ("vpn.customer_gateway_asn", 65001),
                           ("platform.shared_vpc.cidr", "10.99.0.0/16"), ("platform.client_instance_type", "m5.large")):
            with self.assertRaisesRegex(ValueError, "managed by the controller administrator"):
                self.app.save_config({key: value})
        self.app.save_config({"platform.aws_region": self.cfg()["platform"]["aws_region"]})   # unchanged value is fine
        self.assertTrue(self.app.get_config_view()["fields"]["vpn.aws_bgp_asn"]["admin"])

    def test_administrator_can_enable_editing(self):
        with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_ADMIN_EDIT": "1"}):
            self.app.save_config({"vpn.aws_bgp_asn": 64600})
        self.assertEqual(self.cfg()["vpn"]["aws_bgp_asn"], 64600)

    def test_location_must_come_from_the_realm_list(self):
        with self.assertRaisesRegex(ValueError, "not in the administrator's list"):
            self.app.save_config({"infoblox.service_location": "AWS Europe (Frankfurt)"})
        self.app.save_config({"infoblox.service_location": "AWS US East (N. Virginia)"})

    def test_location_stays_locked_until_fully_cleaned(self):
        st = self.ws / "deployment" / "deployment-state" / "demo-1.json"
        st.write_text(json.dumps({"deployment_id": "demo-1", "phase": "aws-cleaned", "portal_url": "https://stage.csp.infoblox.com"}))
        with mock.patch.object(demo_locations, "choices", lambda realm, path=None: []):
            with self.assertRaisesRegex(ValueError, "locked while deployment demo-1"):
                self.app.save_config({"infoblox.service_location": "AWS US West (Oregon)"})
            st.write_text(json.dumps({"deployment_id": "demo-1", "phase": "cleaned"}))
            self.app.save_config({"infoblox.service_location": "AWS US West (Oregon)"})

    def test_location_can_change_while_the_deployment_created_nothing(self):
        st = self.ws / "deployment" / "deployment-state" / "demo-1.json"
        st.write_text(json.dumps({"deployment_id": "demo-1", "phase": "planned", "portal_url": "https://stage.csp.infoblox.com",
                                  "service_location": "AWS Europe (Frankfurt)"}))
        view = self.app.get_config_view()
        self.assertTrue(view["locked"]); self.assertTrue(view["location_open"])
        with self.assertRaisesRegex(ValueError, "locked while deployment demo-1"):      # other footprint fields stay locked
            self.app.save_config({"infoblox.endpoint_size": "M"})
        with self.assertRaisesRegex(ValueError, "not in the administrator's list"):     # still validated against the list
            self.app.save_config({"infoblox.service_location": "AWS Mars (Olympus)"})
        self.app.save_config({"infoblox.service_location": "AWS US East (N. Virginia)"})
        self.assertEqual(self.cfg()["infoblox"]["service_location"], "AWS US East (N. Virginia)")
        st.write_text(json.dumps({"deployment_id": "demo-1", "phase": "planned", "csp_create_posted_at": "2026-12-10T09:00:06Z"}))
        self.assertFalse(self.app.get_config_view()["location_open"])


class Setup(unittest.TestCase):
    def test_setup_takes_the_location_from_the_realm_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"; ws.mkdir(mode=0o700)
            with mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "stage"}):
                sys.modules.pop("demo_launcher", None)
                self.assertEqual(importlib.import_module("demo_launcher")._init_workspace(), 0)
                sys.modules.pop("demo_launcher", None)
            self.assertEqual(yaml.safe_load((ws / "config.yaml").read_text())["infoblox"]["service_location"], "AWS US East (N. Virginia)")


if __name__ == "__main__":
    unittest.main()
