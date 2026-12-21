"""Synthetic DHCP clients are spread over every range of the demo scope.

Observed live 2026-12-18: an extra range 10.10.1.150-10.10.1.160 was created, but all 5 clients kept leasing from the
default range 10.10.1.200-10.10.1.220, so the extra range never showed a lease."""
import ipaddress
import subprocess
import unittest
from pathlib import Path

from helpers import TmpCase, make_cfg

from demo_core.config import DraConfig
from generators import dhcpwire as W
from generators.dhcp import DRADHCPProvider, scope_ranges, synthetic_clients
from test_dhcp_native import MAC, NativeCase  # noqa: F401 (MAC imported for parity with the native tests)
from test_dhcp_providers import FakeRunner

DEFAULT = ("10.10.1.200", "10.10.1.220")
EXTRA = ("10.10.1.150", "10.10.1.160")


class Spread(unittest.TestCase):
    def test_one_range_keeps_the_old_identities(self):
        a = synthetic_clients(3, mac_prefix="02:dd:10", ranges=[DEFAULT])
        self.assertEqual([c.hostname for c in a], ["demo-dhcp-0001", "demo-dhcp-0002", "demo-dhcp-0003"])
        self.assertTrue(all(c.ip is None for c in a))

    def test_round_robin_over_ranges_with_new_clients_for_extras(self):
        a = synthetic_clients(5, mac_prefix="02:dd:10", ranges=[DEFAULT, EXTRA])
        self.assertEqual([(c.hostname, c.ip) for c in a], [
            ("demo-dhcp-0001", "10.10.1.200"), ("demo-dhcp-1001", "10.10.1.150"),
            ("demo-dhcp-0002", "10.10.1.201"), ("demo-dhcp-1002", "10.10.1.151"),
            ("demo-dhcp-0003", "10.10.1.202")])
        self.assertEqual(len({c.mac for c in a}), 5)

    def test_more_clients_than_addresses_ask_for_nothing(self):
        a = synthetic_clients(6, mac_prefix="02:dd:10", ranges=[("10.0.0.10", "10.0.0.10"), ("10.0.0.20", "10.0.0.21")])
        self.assertEqual([c.ip for c in a], ["10.0.0.10", "10.0.0.20", None, "10.0.0.21", None, None])

    def test_scope_ranges_from_config(self):
        cfg = make_cfg("/tmp", ipam={"subnets": [{"address": "10.10.1.0", "cidr": 24, "ranges": [
            {"start": DEFAULT[0], "end": DEFAULT[1]}, {"start": EXTRA[0], "end": EXTRA[1]}]}]})
        self.assertEqual(scope_ranges(cfg), [DEFAULT, EXTRA])


class DrasArgs(TmpCase):
    def test_preferred_address_is_option_50(self):
        r = FakeRunner(lease_ip="10.10.1.150")
        p = DRADHCPProvider("10.20.10.3", DraConfig(use_sudo=False, lease_dir=str(self.tmp / "dhcp"), relay_agent_ip="10.10.1.123"),
                            runner=r)
        (client,) = [c for c in synthetic_clients(2, mac_prefix="02:dd:10", ranges=[DEFAULT, EXTRA]) if c.ip == EXTRA[0]]
        self.assertTrue(p.request(client).ok)
        cmd = r.calls[0]
        opts = [cmd[i + 1] for i, x in enumerate(cmd) if x == "-O"]
        self.assertIn("50:" + ipaddress.IPv4Address("10.10.1.150").packed.hex(), opts)

    def test_discovered_assets_never_send_option_50(self):
        from helpers import make_asset
        r = FakeRunner()
        p = DRADHCPProvider("10.20.10.3", DraConfig(use_sudo=False, lease_dir=str(self.tmp / "dhcp"), relay_agent_ip="10.10.1.123"),
                            runner=r)
        p.request(make_asset(1))
        self.assertFalse(any(x.startswith("50:") for x in r.calls[0]))

    def test_vendored_dras_sends_option_50_in_discover_only(self):
        src = (Path(__file__).resolve().parents[1] / "vendor/dras/dras.c").read_text(encoding="utf-8")
        self.assertIn("popt->discover_only = (option_no == 50);", src)


class NativeClient(NativeCase):
    def test_extra_range_client_gets_its_address(self):
        (client,) = [c for c in synthetic_clients(2, mac_prefix="02:dd:10", ranges=[DEFAULT, EXTRA]) if c.ip == EXTRA[0]]
        res = self.provider().request(client)
        self.assertTrue(res.ok, res.message)
        d, r = self.srv.received
        self.assertEqual((d.msg_name, d.requested_ip), ("DISCOVER", "10.10.1.150"))
        self.assertEqual((r.msg_name, r.requested_ip), ("REQUEST", "10.10.1.150"))
        self.assertEqual(res.ip, "10.10.1.150")


if __name__ == "__main__":
    unittest.main()
