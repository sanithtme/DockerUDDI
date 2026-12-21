"""Extra DNS zones and DHCP ranges set by the SE in step 2 (demo_scope, generated telemetry config, demo_web)."""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

import demo_scope as ds

ud = importlib.import_module("unified_demo")
DEP = "demo-20261210-143817-3b1f8e"
SCOPE = {"subnet": "10.10.1.0", "cidr": 24, "range_start": "10.10.1.200", "range_end": "10.10.1.220"}
RELAY = "10.10.1.123"


class ParseZones(unittest.TestCase):
    def test_text_and_list(self):
        self.assertEqual(ds.parse_zone_names("Corp.Internal., lab.example; x.y"), ["corp.internal", "lab.example", "x.y"])
        self.assertEqual(ds.parse_zone_names(["a.b"]), ["a.b"])
        self.assertEqual(ds.parse_zone_names(""), [])
        self.assertEqual(ds.parse_zone_names(None), [])

    def test_refused(self):
        for bad in ("corp", "-x.internal", "a_b.internal", "acmesystems.com", "a.b, a.b", "a.b c.d e.f g.h i.j", "x." * 101 + "y"):
            with self.assertRaises(ValueError, msg=bad):
                ds.parse_zone_names(bad)
        with self.assertRaises(ValueError):
            ds.parse_zone_names(42)


class ParseRanges(unittest.TestCase):
    def test_text_and_dicts(self):
        self.assertEqual(ds.parse_ranges("10.10.1.150-10.10.1.160, 10.10.1.170 - 10.10.1.171".replace(" - ", "-")),
                         [{"start": "10.10.1.150", "end": "10.10.1.160"}, {"start": "10.10.1.170", "end": "10.10.1.171"}])
        self.assertEqual(ds.parse_ranges([{"start": "10.0.0.5", "end": "10.0.0.5"}]), [{"start": "10.0.0.5", "end": "10.0.0.5"}])
        self.assertEqual(ds.range_text(ds.parse_ranges("10.0.0.5-10.0.0.9")), "10.0.0.5-10.0.0.9")

    def test_refused(self):
        for bad in ("10.0.0.9-10.0.0.5", "10.0.0.1", "nonsense", "10.0.0.0-10.0.1.0",
                    "10.0.0.1-10.0.0.2,10.0.0.3-10.0.0.4,10.0.0.5-10.0.0.6,10.0.0.7-10.0.0.8,10.0.0.9-10.0.0.10"):
            with self.assertRaises(ValueError, msg=bad):
                ds.parse_ranges(bad)


class FitRanges(unittest.TestCase):
    def test_accepts_and_names(self):
        out, problems = ds.fit_ranges(SCOPE, RELAY, ds.parse_ranges("10.10.1.150-10.10.1.160, 10.10.1.230-10.10.1.240"))
        self.assertEqual(problems, [])
        self.assertEqual([r["name"] for r in out], ["demo-range", "demo-range-2", "demo-range-3"])
        self.assertEqual(out[0], {"start": "10.10.1.200", "end": "10.10.1.220", "name": "demo-range"})

    def test_problems(self):
        cases = {"10.10.1.1-10.10.1.10": "outside the usable part",      # AWS reserves .0-.3
                 "10.10.1.250-10.10.1.255": "outside the usable part",   # broadcast
                 "10.10.2.5-10.10.2.9": "outside the usable part",
                 "10.10.1.120-10.10.1.125": "relay address",
                 "10.10.1.210-10.10.1.230": "overlaps"}
        for text, words in cases.items():
            out, problems = ds.fit_ranges(SCOPE, RELAY, ds.parse_ranges(text))
            self.assertEqual(len(out), 1, text)
            self.assertEqual(len(problems), 1, text)
            self.assertIn(words, problems[0], text)

    def test_extras_must_not_overlap_each_other(self):
        out, problems = ds.fit_ranges(SCOPE, RELAY, ds.parse_ranges("10.10.1.150-10.10.1.160, 10.10.1.155-10.10.1.165"))
        self.assertEqual(len(out), 2)
        self.assertIn("overlaps", problems[0])


class ZoneEntries(unittest.TestCase):
    def test_appends_with_demo_records(self):
        base = [{"fqdn": "demo.internal.", "records": []}]
        zones = ds.zone_entries(base, ["corp.internal", "acmesystems.com"])
        self.assertEqual([z["fqdn"] for z in zones], ["acmesystems.com.", "corp.internal."])   # old default renamed
        self.assertEqual(zones[1]["records"], ds.DEMO_RECORDS)
        self.assertIsNot(zones[1]["records"], ds.DEMO_RECORDS)
        self.assertEqual(len(base), 1)                                   # input not mutated


class GeneratedConfig(unittest.TestCase):
    def build(self, extra_zones, extra_ranges):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.yaml"
            p.write_text("infoblox: {realm: us, base_url: 'https://csp.infoblox.com'}\n"
                         "platform: {shared_vpc: {client_subnet_cidr: 10.10.1.0/24}}\n"
                         "services: {dhcp_enabled: true}\n"
                         "telemetry_integration:\n  dhcp: {subnet: 10.40.0.0, cidr: 24, range_start: 10.40.0.100, range_end: 10.40.0.200,"
                         f" relay_agent_ip: {RELAY}, extra_ranges: {extra_ranges!r}}}\n"
                         f"  zones: {{extra: {extra_zones!r}, zones: [{{fqdn: demo.internal., records: [{{name: host1, type: A, rdata: {{address: 10.99.0.10}}}}]}}]}}\n",
                         encoding="utf-8")
            st = {"deployment_id": DEP, "service_ip": "10.20.8.3", "portal_url": "https://csp.infoblox.com"}
            with mock.patch.object(ud, "check_state", return_value="https://csp.infoblox.com"):
                return ud.build_telemetry_config(p, st)

    def test_extras_are_prefixed_and_added(self):
        cfg = self.build("corp.internal, lab.example", "10.10.1.150-10.10.1.160")
        self.assertEqual([z["fqdn"] for z in cfg["zones"]["zones"]],
                         ["3b1f8e.acmesystems.com.", "3b1f8e.corp.internal.", "3b1f8e.lab.example."])
        self.assertIn("host2.3b1f8e.corp.internal", cfg["dns"]["normal_domains"])
        self.assertEqual(cfg["ipam"]["subnets"][0]["ranges"],
                         [{"start": "10.10.1.200", "end": "10.10.1.220", "name": "demo-range"},
                          {"start": "10.10.1.150", "end": "10.10.1.160", "name": "demo-range-2"}])

    def test_default_zone_passes_the_zone_manager_suffix_guard(self):
        from ddi_zones import parse_zone_specs
        from demo_core.config import config_from_dict
        cfg = self.build("corp.internal", "")
        assert ".acmesystems.com." in cfg["zones"]["allowed_suffixes"]
        z = cfg["zones"]
        raw = {"dns": {"server": "10.20.8.3"}, "zones": {"enabled": True, "allowed_suffixes": z["allowed_suffixes"], "zones": z["zones"]}}
        specs = parse_zone_specs(config_from_dict(raw))
        self.assertEqual([x.fqdn for x in specs], ["3b1f8e.acmesystems.com.", "3b1f8e.corp.internal."])
        raw["zones"]["zones"] = [{"fqdn": "other.com.", "records": []}]           # other public names stay refused
        with self.assertRaises(Exception):
            parse_zone_specs(config_from_dict(raw))

    def test_bad_extras_are_left_out_not_fatal(self):
        cfg = self.build("bad", "10.10.1.120-10.10.1.125")
        self.assertEqual([z["fqdn"] for z in cfg["zones"]["zones"]], ["3b1f8e.acmesystems.com."])
        self.assertEqual(len(cfg["ipam"]["subnets"][0]["ranges"]), 1)


class WebConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        ws = Path(self.tmp.name) / "ws"; ws.mkdir(mode=0o700)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_DEMO_WORKSPACE": str(ws), "INFOBLOX_DEMO_REALM": "us"}); self.env.start()
        os.environ.pop("INFOBLOX_API_KEY", None); os.environ.pop("INFOBLOX_DEMO_ADMIN_EDIT", None)
        sys.modules.pop("demo_web.app", None)
        self.app = importlib.import_module("demo_web.app"); self.ws = ws
        self.app._session_api_key = None
        cfg = self.app._template()
        cfg.setdefault("platform", {}).setdefault("shared_vpc", {})["client_subnet_cidr"] = "10.10.1.0/24"
        cfg.setdefault("telemetry_integration", {}).setdefault("dhcp", {})["relay_agent_ip"] = RELAY
        (ws / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

    def tearDown(self):
        self.env.stop(); sys.modules.pop("demo_web.app", None); self.tmp.cleanup()

    def test_fields_are_se_editable(self):
        for k in self.app.EXTRA_KEYS:
            self.assertFalse(self.app.CONFIG_FIELDS[k].get("admin"), k)

    def test_save_and_view(self):
        view = self.app.save_config({"telemetry_integration.zones.extra": "corp.internal",
                                     "telemetry_integration.dhcp.extra_ranges": "10.10.1.150-10.10.1.160"})
        saved = yaml.safe_load((self.ws / "config.yaml").read_text(encoding="utf-8"))["telemetry_integration"]
        self.assertEqual(saved["zones"]["extra"], ["corp.internal"])
        self.assertEqual(saved["dhcp"]["extra_ranges"], [{"start": "10.10.1.150", "end": "10.10.1.160"}])
        self.assertEqual(view["applied"]["state"], "later")             # no deployment yet
        v = self.app.get_config_view()
        flat = v["values"]
        self.assertEqual(flat.get("telemetry_integration.zones.extra"), "corp.internal")
        self.assertEqual(flat.get("telemetry_integration.dhcp.extra_ranges"), "10.10.1.150-10.10.1.160")
        self.assertEqual(v["dhcp_scope"]["relay"], RELAY)

    def test_refuses_bad_values(self):
        for values, words in (({"telemetry_integration.zones.extra": "corp"}, "zone"),
                              ({"telemetry_integration.dhcp.extra_ranges": "10.10.1.120-10.10.1.125"}, "relay address")):
            with self.assertRaises(ValueError) as cm:
                self.app.save_config(values)
            self.assertIn(words, str(cm.exception))

    def test_clearing(self):
        self.app.save_config({"telemetry_integration.zones.extra": "corp.internal"})
        self.app.save_config({"telemetry_integration.zones.extra": ""})
        saved = yaml.safe_load((self.ws / "config.yaml").read_text(encoding="utf-8"))
        self.assertFalse((saved["telemetry_integration"].get("zones") or {}).get("extra"))

    def test_apply_extra_states(self):
        ready = {"deployment_id": DEP, "phase": "ready"}
        with mock.patch.object(self.app, "_active_state", return_value={"deployment_id": DEP, "phase": "planned"}):
            self.assertEqual(self.app._apply_extra()["state"], "later")
        with mock.patch.object(self.app, "_active_state", return_value=ready):
            self.assertEqual(self.app._apply_extra()["state"], "pending")      # no key
            self.app._session_api_key = "x" * 64
            with mock.patch.object(self.app, "start_job", return_value={"id": "j1"}) as sj:
                r = self.app._apply_extra()
            self.assertEqual((r["state"], r["job"]), ("mapping", "j1"))
            self.assertEqual(sj.call_args.args[:2], ("telemetry", ["--", "map"]))
            with mock.patch.object(self.app, "start_job", side_effect=RuntimeError("another job is running")):
                self.assertEqual(self.app._apply_extra()["state"], "pending")


if __name__ == "__main__":
    unittest.main()
