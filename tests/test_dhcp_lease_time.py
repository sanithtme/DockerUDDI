"""DHCP lease time on the demo subnet: 8 hours by default, so synthetic leases stay visible in the Infoblox Portal."""
import importlib
import unittest

from ddi_zones import IpamManager
from test_ipam import IpamCase

ud = importlib.import_module("unified_demo")


class LeaseTime(IpamCase):
    def subnet(self):
        (sn,) = self.state.subnets.values()
        return sn

    def test_new_subnet_gets_eight_hours_with_override(self):
        IpamManager(self.cfg(), sleep=lambda s: None).apply()
        sn = self.subnet()
        self.assertEqual(sn["dhcp_config"]["lease_time"], 28800)
        self.assertEqual(sn["inheritance_sources"]["dhcp_config"]["lease_time"], {"action": "override"})

    def test_existing_subnet_is_corrected_and_other_settings_kept(self):
        IpamManager(self.cfg(lease_time_seconds=0), sleep=lambda s: None).apply()
        sn = self.subnet()
        self.assertNotIn("dhcp_config", sn)
        sn["dhcp_config"] = {"lease_time": 3600, "allow_unknown": True}
        res = IpamManager(self.cfg(), sleep=lambda s: None).apply()
        self.assertEqual(self.subnet()["dhcp_config"], {"lease_time": 28800, "allow_unknown": True})
        self.assertTrue(any("lease time 3600 -> 28800s" in n for n in res.notes))

    def test_no_patch_when_already_right_or_disabled(self):
        IpamManager(self.cfg(), sleep=lambda s: None).apply()
        before = len(self.writes())
        IpamManager(self.cfg(), sleep=lambda s: None).apply()
        IpamManager(self.cfg(lease_time_seconds=0), sleep=lambda s: None).apply()
        self.assertEqual(len(self.writes()), before)

    def test_dry_run_changes_nothing(self):
        IpamManager(self.cfg(lease_time_seconds=0), sleep=lambda s: None).apply()
        self.subnet()["dhcp_config"] = {"lease_time": 3600}
        before = len(self.writes())
        IpamManager(self.cfg(), sleep=lambda s: None).apply(dry_run=True)
        self.assertEqual(len(self.writes()), before)


class GeneratedSetting(unittest.TestCase):
    def test_hours_to_seconds(self):
        self.assertEqual(ud.lease_seconds({}), 28800)
        self.assertEqual(ud.lease_seconds({"lease_hours": 12}), 43200)
        self.assertEqual(ud.lease_seconds({"lease_hours": 0}), 0)
        self.assertEqual(ud.lease_seconds({"lease_hours": 0.25}), 3600)      # at least 1 hour
        self.assertEqual(ud.lease_seconds({"lease_hours": 1000}), 168 * 3600)
        self.assertEqual(ud.lease_seconds({"lease_hours": "x"}), 28800)


if __name__ == "__main__":
    unittest.main()
