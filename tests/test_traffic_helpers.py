"""Capability-scoped traffic helpers: the spoof-DNS helper protocol and packet format, the helper
readiness check, DHCP provider selection, and the container capabilities. No packets are sent."""
from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HELPER_SRC = ROOT / "helpers" / "ibdemo-dnssend" / "ibdemo-dnssend.c"
LINUX = sys.platform.startswith("linux")


def fake_helper(tmp: Path, *, startup="READY", reply="OK") -> tuple[Path, Path]:
    """A stand-in for ibdemo-dnssend that speaks the same line protocol and records its input."""
    log = tmp / "lines.txt"
    script = tmp / "fake-dnssend"
    script.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys
        open({str(log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
        print({startup!r}, flush=True)
        if {startup!r} != "READY":
            sys.exit(3)
        for line in sys.stdin:
            open({str(log)!r}, "a").write(line)
            print({reply!r}, flush=True)
        """))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


@unittest.skipUnless(LINUX, "helper processes are exercised on the Linux runtime")
class SpoofResolverHelper(unittest.TestCase):
    def setUp(self):
        from demo_core.models import Asset
        from generators.dns import DNSRunSettings, SpoofResolver
        self.SpoofResolver, self.tmp = SpoofResolver, Path(tempfile.mkdtemp())
        self.asset = Asset(asset_id="a1", hostname="h1", ip="10.40.0.150")
        self.settings = DNSRunSettings(server="10.20.7.3")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_queries_go_through_the_helper(self):
        script, log = fake_helper(self.tmp)
        r = self.SpoofResolver(helper=str(script))
        self.assertEqual(r.via, "helper")
        a = r("www.example.com", "A", self.asset, self.settings)
        b = r("0.150.40.10.in-addr.arpa", "PTR", self.asset, self.settings)
        r.close()
        self.assertTrue(a.ok and b.ok)
        self.assertEqual(log.read_text().splitlines(),
                         ["--server 10.20.7.3", "10.40.0.150 A www.example.com", "10.40.0.150 PTR 0.150.40.10.in-addr.arpa"])

    def test_helper_refusals_are_reported(self):
        script, _ = fake_helper(self.tmp, reply="ERR source 8.8.8.8 is not a private IPv4 address")
        res = self.SpoofResolver(helper=str(script))("x.com", "A", self.asset, self.settings)
        self.assertFalse(res.ok)
        self.assertIn("not a private IPv4", res.error)

    def test_startup_failure_is_reported_once_not_retried(self):
        script, log = fake_helper(self.tmp, startup="ERR raw socket: Operation not permitted")
        r = self.SpoofResolver(helper=str(script))
        first = r("x.com", "A", self.asset, self.settings)
        second = r("y.com", "A", self.asset, self.settings)
        self.assertIn("Operation not permitted", first.error)
        self.assertIn("Operation not permitted", second.error)
        self.assertEqual(log.read_text().count("--server"), 1)

    def test_helper_only_sends_to_port_53(self):
        script, _ = fake_helper(self.tmp)
        from dataclasses import replace
        res = self.SpoofResolver(helper=str(script))("x.com", "A", self.asset, replace(self.settings, port=5353))
        self.assertFalse(res.ok)
        self.assertIn("UDP 53", res.error)


@unittest.skipUnless(LINUX and shutil.which("cc"), "needs a C compiler (Linux)")
class DnsSendBinary(unittest.TestCase):
    """Compile the real helper and check the packets it builds (--print: no socket, no privileges)."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.bin = cls.tmp / "ibdemo-dnssend"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.bin), str(HELPER_SRC)], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_helper(self, server, *lines, print_only=True):
        args = [str(self.bin), "--server", server] + (["--print"] if print_only else [])
        p = subprocess.run(args, input="".join(l + "\n" for l in lines), capture_output=True, text=True, timeout=10)
        return p.returncode, p.stdout.splitlines()

    def test_packet_is_a_valid_spoofed_dns_query(self):
        from scapy.all import DNS, IP, UDP
        rc, out = self.run_helper("10.20.7.3", "10.40.0.150 AAAA www.Example.com.")
        self.assertEqual((rc, out[0]), (0, "READY"))
        raw = bytes.fromhex(out[1].split()[1])
        pkt = IP(raw)
        self.assertEqual((pkt.src, pkt.dst, pkt.proto, pkt.ttl), ("10.40.0.150", "10.20.7.3", 17, 64))
        q = pkt[DNS].qd[0]
        self.assertEqual((pkt[UDP].dport, q.qname, q.qtype, pkt[DNS].rd), (53, b"www.Example.com.", 28, 1))
        rebuilt = IP(raw); del rebuilt.chksum; del rebuilt[UDP].chksum
        self.assertEqual(bytes(IP(bytes(rebuilt))), raw, "IP and UDP checksums must be correct")

    def test_refuses_public_addresses_bad_names_and_types(self):
        rc, out = self.run_helper("8.8.8.8")
        self.assertEqual(rc, 2)
        self.assertIn("private IPv4", out[0])
        _, out = self.run_helper("10.20.7.3", "8.8.8.8 A x.com", "10.1.1.1 HTTPS x.com", "10.1.1.1 A bad..name",
                                 "10.1.1.1 A " + "a" * 64 + ".com", "10.1.1.1 A semi;colon.com", "nonsense")
        self.assertEqual(out[0], "READY")
        self.assertTrue(all(l.startswith("ERR ") for l in out[1:]), out)
        self.assertEqual(len(out), 7)

    def test_without_capability_it_fails_closed(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        rc, out = self.run_helper("10.20.7.3", "10.40.0.150 A x.com", print_only=False)
        self.assertEqual(rc, 3)
        self.assertIn("raw socket", out[0])


class HelperReadiness(unittest.TestCase):
    def setUp(self):
        import traffic_helpers
        self.th = traffic_helpers

    def test_file_capability_attribute_is_decoded(self):
        raw = struct.pack("<IIIII", 0x02000001, (1 << 10) | (1 << 13), 0, 0, 0)   # v2, effective, bind+raw
        orig = os.getxattr if hasattr(os, "getxattr") else None
        try:
            os.getxattr = lambda path, name: raw
            caps, eff = self.th.file_caps("/x")
        finally:
            if orig: os.getxattr = orig
            else: del os.getxattr
        self.assertEqual((caps, eff), ({10, 13}, True))

    def test_check_reports_each_gap(self):
        th = self.th
        good = {"/d": ({10, 13}, True), "/s": ({13}, True)}
        th.file_caps, th.bounding_set = (lambda p: good.get(p)), (lambda: {10, 13})
        ready = lambda *a, **k: subprocess.CompletedProcess(a, 0, "READY\n", "")
        self.assertEqual(th.check(dnssend="/s", dras="/d", run=ready)[0], True)
        th.bounding_set = lambda: {13}
        ok, detail = th.check(dnssend="/s", dras="/d", run=ready)
        self.assertFalse(ok); self.assertIn("--cap-add NET_BIND_SERVICE", detail)
        th.bounding_set = lambda: {10, 13}
        failing = lambda *a, **k: subprocess.CompletedProcess(a, 3, "ERR raw socket: Operation not permitted\n", "")
        ok, detail = th.check(dnssend="/s", dras="/d", run=failing)
        self.assertFalse(ok); self.assertIn("Operation not permitted", detail)
        ok, detail = th.check(dnssend="/missing", dras="/d", run=ready)
        self.assertFalse(ok); self.assertIn("lacks file capability", detail)
        importlib.reload(th)


class DhcpProviderSelection(unittest.TestCase):
    def test_unified_config_prefers_dras_without_sudo(self):
        spec = importlib.util.spec_from_file_location("unified_demo_t", ROOT / "backend" / "unified_demo.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        cfg = yaml.safe_load((ROOT / "config" / "unified.example.yaml").read_text())
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yaml"; p.write_text(yaml.safe_dump(cfg))
            out = m.build_telemetry_config(p, {"deployment_id": "demo-1", "service_ip": "10.20.7.3",
                                               "portal_url": "https://csp.infoblox.com", "phase": "ready"})
        self.assertEqual(out["dhcp"]["provider"], "auto")
        self.assertIs(out["dhcp"]["dra"]["use_sudo"], False)

    def test_containers_allow_only_the_helper_capabilities(self):
        import demo_workspace as dw
        args = dw.docker_args(dw.record("sanith", "ACME", "us"))
        adds = [args[i + 1] for i, a in enumerate(args) if a == "--cap-add"]
        self.assertEqual(sorted(adds), ["NET_BIND_SERVICE", "NET_RAW"])
        self.assertIn("ALL", args[args.index("--cap-drop") + 1])
        self.assertNotIn("--privileged", args)
        installer = (ROOT / "install-demo.sh").read_text()
        self.assertIn("--cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE", installer)


if __name__ == "__main__":
    unittest.main()
