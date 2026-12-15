"""Synthetic DHCP as validated live on 2026-12-14: key shape check, the deployment's earlier IP space, strict
dras success, per-client outcomes, totals, the portal lease check and the checks made before sending."""
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml
from fake_ddi_api import KEY, start_fake_ddi
from fake_dhcp_server import FakeDhcp
from helpers import TmpCase, make_asset, make_cfg

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import unified_demo  # noqa: E402
from ddi_zones import DdiApiError, IpamManager
from demo_apikey import ApiKeyError, clean_api_key, key_hint
from demo_cli.main import main
from demo_core.config import DraConfig
from generators.dhcp import (DHCPResult, DRADHCPProvider, MockDHCPProvider, NativeDHCPProvider, _udp_port_in_use,
                             dora_totals, format_totals, outcome_for, send_problems, synthetic_clients, verify_leases)

HOST = "dhcp/host/4569789"
DEP = "demo-20261214-042114-b2de56"
SUBNET = {"address": "172.31.32.0", "cidr": 20, "name": "vpc-demo",
          "ranges": [{"start": "172.31.47.100", "end": "172.31.47.120", "name": "demo-range"}]}
TAG = {"ManagedBy": "asset-insights-ddi-demo"}


class ApiKey(unittest.TestCase):
    def test_surrounding_whitespace_is_removed(self):
        self.assertEqual(clean_api_key("  " + "a" * 64 + "\n"), "a" * 64)

    def test_stray_character_is_refused_by_position_only(self):
        key = "ab" + "\x1b" + "c" * 62
        with self.assertRaisesRegex(ApiKeyError, "position 3 of 65") as cm:
            clean_api_key(key)
        self.assertNotIn("ccc", str(cm.exception))

    def test_hint_for_unusual_shape(self):
        self.assertEqual(key_hint("0123456789abcdef" * 4), "")
        hint = key_hint("0123456789abcdef" * 4 + "~")
        self.assertIn("65 characters with 1 non-hex", hint)
        self.assertNotIn("0123456789abcdef", hint)


class Naming(unittest.TestCase):
    def test_hostname_prefix_and_legacy_space(self):
        self.assertEqual(unified_demo.synthetic_hostname_prefix(DEP), "dhcp-b2de56")
        self.assertEqual(unified_demo.ip_space_name(DEP), DEP)
        self.assertEqual(unified_demo.legacy_ip_space_names(DEP), ["demo-" + DEP])
        self.assertEqual(unified_demo.legacy_ip_space_names("x1"), [])   # 'demo-x1' is already the current name

    def test_clients_are_namespaced(self):
        a, b = synthetic_clients(2, hostname_prefix="dhcp-b2de56", mac_prefix="02:97:09")
        self.assertEqual((a.hostname, a.mac, b.mac), ("dhcp-b2de56-0001", "02:97:09:00:00:01", "02:97:09:00:00:02"))


class IpamSpace(TmpCase):
    def setUp(self):
        super().setUp()
        os.environ["INFOBLOX_API_KEY"] = KEY
        self.addCleanup(os.environ.pop, "INFOBLOX_API_KEY", None)
        self.api, self.url = start_fake_ddi()
        self.addCleanup(lambda: (self.api.shutdown(), self.api.server_close()))
        self.state = self.api.state

    def cfg(self, **over):
        z = {"base_url": self.url, "dhcp_host": HOST, "wait_seconds": 0, "subnets": [SUBNET],
             "ip_space": DEP, "legacy_ip_spaces": ["demo-" + DEP]}
        z.update(over)
        return make_cfg(self.tmp, ipam=z)

    def seed_legacy(self, tags=TAG):
        sid = "ipam/ip_space/legacy"
        self.state.spaces[sid] = {"id": sid, "name": "demo-" + DEP, "tags": tags, "provider_type": "ubiquity"}
        self.state.host_space[HOST] = sid
        return sid

    def test_earlier_space_is_used_when_the_host_serves_it(self):
        sid = self.seed_legacy()
        res = IpamManager(self.cfg()).apply()
        self.assertEqual((res.space, res.space_created), ("demo-" + DEP, False))
        self.assertTrue(any("earlier IP space" in n for n in res.notes))
        self.assertEqual([sn["space"] for sn in self.state.subnets.values()], [sid])
        self.assertEqual([sp["name"] for sp in self.state.spaces.values()], ["demo-" + DEP])  # no second space

    def test_earlier_space_without_the_tag_is_never_adopted(self):
        self.seed_legacy(tags={"ManagedBy": "someone-else"})
        with self.assertRaisesRegex(DdiApiError, "has no ManagedBy=asset-insights-ddi-demo tag"):
            IpamManager(self.cfg()).apply()
        self.assertEqual(self.state.subnets, {})

    def test_new_deployment_uses_the_current_name(self):
        res = IpamManager(self.cfg()).apply()
        self.assertEqual((res.space, res.space_created), (DEP, True))

    def test_host_tied_to_a_foreign_space_explains_and_changes_nothing(self):
        sid = "ipam/ip_space/other"
        self.state.spaces[sid] = {"id": sid, "name": "someone-elses", "tags": None, "provider_type": "ubiquity"}
        self.state.host_space[HOST] = sid
        with self.assertRaisesRegex(DdiApiError, "assigned to ip_space: 'someone-elses'.*serves only one"):
            IpamManager(self.cfg(legacy_ip_spaces=[])).apply()
        self.assertEqual(self.state.subnets, {})

    def test_lease_lookup_is_filtered_by_address(self):
        mgr = IpamManager(self.cfg())
        self.assertEqual(mgr.lease_for("172.31.47.101")["hwaddr"], "AA:BB:CC:DD:EE:01")
        self.assertIsNone(mgr.lease_for("172.31.47.199"))
        q = [q for m, p, q, _b in self.state.log if p.endswith("/dhcp/lease")][-1]
        self.assertEqual(q["_filter"], ['address=="172.31.47.199"'])
        with self.assertRaises(ValueError):
            mgr.lease_for('1.2.3.4" or address!="')


def _ok(ip, mac, op="request"):
    return DHCPResult(f"c-{ip}", op, True, mac, ip, "ACK", dora={"discover": 1, "offer": 1, "request": 1, "ack": 1})


class Outcomes(unittest.TestCase):
    def test_each_stage_is_named(self):
        cases = [({"discover": 1}, False, "no-offer"), ({"discover": 1, "offer": 1, "request": 1}, False, "offer-no-ack"),
                 ({"discover": 1, "offer": 1, "request": 1, "nak": 1}, False, "nak"),
                 ({"discover": 1, "offer": 1, "request": 1, "ack": 1}, True, "dora-complete"),
                 ({"discover": 1, "offer": 1, "request": 1, "ack": 1}, False, "failed")]
        for dora, ok, want in cases:
            self.assertEqual(outcome_for(DHCPResult("c", "request", ok, dora=dora)), want, dora)
        self.assertEqual(outcome_for(DHCPResult("c", "request", True, dry_run=True)), "dry-run")

    def test_totals_come_from_the_results(self):
        rs = [_ok("10.10.1.200", "02:97:09:00:00:01"),
              DHCPResult("c2", "request", False, "02:97:09:00:00:02", dora={"discover": 1}, message="no OFFER"),
              _ok("10.10.1.200", "02:97:09:00:00:01", op="renew")]
        rs[0].lease_check = "confirmed"
        t = dora_totals(rs)
        self.assertEqual((t["clients"], t["discover"], t["offer"], t["ack"], t["leases"], t["failed"], t["confirmed"]),
                         (2, 2, 1, 1, 1, 1, 1))
        self.assertIn("DISCOVER 2, OFFER 1, REQUEST 1, ACK 1, NAK 0; leases 1, failed 1; in portal: confirmed 1",
                      format_totals(t))


class DrasStrict(TmpCase):
    def provider(self, stdout, lease_line=None):
        def run(cmd, timeout):
            if lease_line is not None:
                Path(cmd[cmd.index("-o") + 1]).write_text(lease_line)
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        return DRADHCPProvider("10.20.9.3", DraConfig(relay_agent_ip="10.10.1.123", use_sudo=False,
                                                      lease_dir=str(self.tmp / "d")), runner=run)

    LIVE = ("Discoveries sent:      1\nOffers Received:       1\nRequests sent:         1\n"
            "Acks Received:         1\nNaks received:         0\n")

    def test_live_output_is_a_complete_dora(self):
        line = ("02:97:09:ff:00:01 10.10.1.200     - 10.20.9.3       GIADDR:10.10.1.123 OPT:51:00001C20 "
                "CTIME:1797238812 OPT:12:646863702D746573742D30303031\n")
        res = self.provider(self.LIVE, line).perform("request", make_asset(1))
        self.assertEqual((res.ok, res.ip, res.outcome, res.message), (True, "10.10.1.200", "dora-complete", "ACK 10.10.1.200"))

    def test_ack_without_a_lease_line_is_not_a_lease(self):
        res = self.provider(self.LIVE, "").perform("request", make_asset(1))
        self.assertFalse(res.ok)
        self.assertIn("lease not confirmed", res.message)

    def test_exit_zero_without_counters_is_not_success(self):
        res = self.provider("done\n").perform("request", make_asset(1))
        self.assertFalse(res.ok)
        self.assertIn("without an ACK count", res.message)

    def test_nak_is_reported(self):
        res = self.provider("Discoveries sent: 1\nOffers Received: 1\nAcks Received: 0\nNaks received: 1\n").perform(
            "request", make_asset(1))
        self.assertEqual((res.ok, res.outcome), (False, "nak"))


class LeaseCheck(unittest.TestCase):
    def test_confirmed_pending_and_unavailable(self):
        a, b, c = _ok("10.10.1.200", "02:97:09:00:00:01"), _ok("10.10.1.201", "02:97:09:00:00:02"), _ok("10.10.1.202", "02:97:09:00:00:03")
        portal = {"10.10.1.200": {"address": "10.10.1.200", "hardware": "02:97:09:00:00:01"},
                  "10.10.1.201": {"address": "10.10.1.201", "hardware": "02:aa:aa:00:00:09"}}   # someone else's lease

        def lookup(ip):
            if ip == "10.10.1.202":
                raise DdiApiError("HTTP 500")
            return portal.get(ip)
        clock = [0.0]
        sleeps = []
        verify_leases([a, b, c], lookup, wait_seconds=60, interval=20, sleep=lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)),
                      clock=lambda: clock[0])
        self.assertEqual((a.lease_check, b.lease_check, c.lease_check), ("confirmed", "pending", "unavailable"))
        self.assertEqual(sleeps, [20, 20, 20])     # retried until the 60 s wait ran out

    def test_lease_appearing_later_is_confirmed(self):
        r = _ok("10.10.1.200", "02:97:09:00:00:01")
        seen = iter([None, {"address": "10.10.1.200", "hwaddr": "02-97-09-00-00-01"}])
        verify_leases([r], lambda ip: next(seen), wait_seconds=60, interval=1, sleep=lambda s: None)
        self.assertEqual(r.lease_check, "confirmed")


class BeforeSending(TmpCase):
    def cfg(self, **dra):
        d = {"relay_agent_ip": "127.0.0.1", "use_sudo": False}
        d.update(dra)
        return make_cfg(self.tmp, dhcp={"server": "127.0.0.1", "dra": d})

    def test_port_in_use_is_read_from_proc(self):
        f = self.tmp / "udp"
        f.write_text("  sl  local_address rem_address   st\n   0: 7B010A0A:0043 00000000:0000 07\n")
        self.assertTrue(_udp_port_in_use(67, str(f)))
        self.assertFalse(_udp_port_in_use(68, str(f)))
        self.assertIsNone(_udp_port_in_use(67, str(self.tmp / "missing")))

    def test_problems_are_named(self):
        f = self.tmp / "udp"
        f.write_text("  sl  local_address\n   0: 00000000:0043 00000000:0000 07\n")
        cfg = self.cfg(relay_agent_ip="192.0.2.77", binary="no-such-dras", renew_binary="no-such-dras")
        prov = DRADHCPProvider("127.0.0.1", cfg.dhcp.dra, 67, runner=lambda c, t: None)
        text = "\n".join(send_problems(cfg, prov, proc_udp=str(f)))
        self.assertIn("'no-such-dras' not found", text)
        self.assertIn("UDP port 67 is already in use", text)
        self.assertIn("192.0.2.77 is not an address of this host", text)

    def test_mock_and_healthy_native_have_no_problems(self):
        cfg = self.cfg()
        self.assertEqual(send_problems(cfg, MockDHCPProvider()), [])
        f = self.tmp / "udp"
        f.write_text("  sl  local_address\n")
        native = NativeDHCPProvider("127.0.0.1", cfg.dhcp.dra, cfg.dhcp.native, 67)
        self.assertEqual(send_problems(cfg, native, proc_udp=str(f)), [])


class SyntheticEndToEnd(TmpCase):
    """`demo dhcp synthetic` against the fake DHCP server (native provider) and the fake DDI API: DORA happens,
    the totals come from the exchange, and the lease check finds the lease the portal reports for that MAC."""

    def setUp(self):
        super().setUp()
        os.environ["INFOBLOX_API_KEY"] = KEY
        self.addCleanup(os.environ.pop, "INFOBLOX_API_KEY", None)
        self.dhcp = FakeDhcp()
        self.addCleanup(self.dhcp.stop)
        self.api, self.url = start_fake_ddi()
        self.addCleanup(lambda: (self.api.shutdown(), self.api.server_close()))
        raw = {"infrastructure": {"type": "mock"}, "store": {"path": str(self.tmp / "a.json")},
               "reporting": {"output_dir": str(self.tmp / "r"), "state_dir": str(self.tmp / "s")},
               "dhcp": {"provider": "native", "server": "127.0.0.1", "port": self.dhcp.port, "delay_between": 0,
                        "hostname_prefix": "dhcp-b2de56", "lease_check_seconds": 5, "lease_check_interval": 0.05,
                        "dra": {"relay_agent_ip": "127.0.0.1", "lease_dir": str(self.tmp / "d")},
                        "native": {"listen_port": 0, "timeout": 1.0, "retries": 1}},
               "ipam": {"enabled": True, "base_url": self.url, "dhcp_host": HOST, "wait_seconds": 0,
                        "subnets": [SUBNET]}}
        (self.tmp / "c.yaml").write_text(yaml.safe_dump(raw))

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["-c", str(self.tmp / "c.yaml"), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_two_clients_dora_and_lease_check(self):
        # the portal "has" the first lease only; the second stays pending
        self.api.state.leases.append({"id": "dhcp/lease/9", "address": "172.31.47.100", "hwaddr": "02:97:09:00:00:01"})
        code, out, err = self.cli("dhcp", "synthetic", "--count", "2", "--mac-prefix", "02:97:09",
                                  "--state-dir", str(self.tmp / "syn"), "--no-ensure-network")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.dhcp.leases, {"02:97:09:00:00:01": "172.31.47.100", "02:97:09:00:00:02": "172.31.47.101"})
        self.assertIn("dhcp-b2de56-0001", out)
        self.assertIn("clients 2: DISCOVER 2, OFFER 2, REQUEST 2, ACK 2, NAK 0; leases 2, failed 0; "
                      "in portal: confirmed 1, not visible yet 1", out)
        self.assertIn("not visible in the portal yet", out)
        self.assertIn("built-in native relay client, because 'dras' is not selected", out)
        import json as _json
        rows = [_json.loads(x) for x in (self.tmp / "s" / "run_ledger.jsonl").read_text().splitlines() if x.strip()]
        dhcp = [r for r in rows if r.get("kind") == "dhcp"]
        self.assertEqual(len(dhcp), 2)
        self.assertEqual(len({r["run"] for r in dhcp}), 1)                     # one run id groups the run
        self.assertEqual({r["outcome"] for r in dhcp}, {"dora-complete"})
        self.cli("dhcp", "synthetic", "--count", "1", "--mac-prefix", "02:97:09", "--state-dir", str(self.tmp / "syn"),
                 "--lease-wait", "0", "--no-ensure-network")
        rows = [_json.loads(x) for x in (self.tmp / "s" / "run_ledger.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len({r["run"] for r in rows if r.get("kind") == "dhcp"}), 2)  # a second run gets its own id

    def test_silent_server_is_no_offer(self):
        self.dhcp.mode = "silent"
        code, out, _ = self.cli("dhcp", "synthetic", "--count", "1", "--mac-prefix", "02:97:09",
                                "--state-dir", str(self.tmp / "syn"), "--lease-wait", "0", "--no-ensure-network")
        self.assertEqual(code, 3)
        self.assertIn("no-offer", out)
        self.assertIn("DISCOVER 1, OFFER 0", out)


if __name__ == "__main__":
    unittest.main()
