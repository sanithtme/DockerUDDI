"""Host-wide reservation registry (no AWS or CSP calls).

Covers atomic reservation across concurrent processes (stand-ins for runtimes in different containers and realms),
idempotency, refusal of networks held by another deployment, plan leases, release after verified cleanup, AWS-used
networks, unique MAC prefixes, the DHCP lock, and the engine refusing a saved plan whose network another runtime holds."""
from __future__ import annotations

import importlib.util
import json
import multiprocessing as mp
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import demo_allocator
from demo_allocator import AllocationError, Allocator

TUNNELS = [f"169.254.{t}.0/30" for t in range(21, 255)]
POOL = dict(pool="10.20.0.0/16", prefix=24, tunnel_candidates=TUNNELS, aws_service=set(), aws_tunnels=set())


def _reserve(args):
    path, i = args
    return Allocator(path).reserve_networks(f"demo-p{i}", runtime_id=f"rt-{i}", realm=["us", "eu", "au", "stage"][i % 4], **POOL)


class Registry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "allocations.db"
        self.a = Allocator(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_concurrent_runtimes_never_share_a_network(self):
        with mp.get_context("spawn").Pool(8) as pool:
            got = pool.map(_reserve, [(str(self.path), i) for i in range(16)])
        services = [s for s, _ in got]; tunnels = [t for _, ts in got for t in ts]
        self.assertEqual(len(set(services)), 16)
        self.assertEqual(len(set(tunnels)), 32)

    def test_same_deployment_gets_the_same_reservation(self):
        first = self.a.reserve_networks("demo-1", **POOL)
        self.assertEqual(self.a.reserve_networks("demo-1", **POOL), first)
        self.assertEqual(first, ("10.20.0.0/24", TUNNELS[:2]))

    def test_aws_used_networks_are_skipped(self):
        svc, tun = self.a.reserve_networks("demo-1", **{**POOL, "aws_service": {"10.20.0.0/24"}, "aws_tunnels": set(TUNNELS[:3])})
        self.assertEqual((svc, tun), ("10.20.1.0/24", TUNNELS[3:5]))

    def test_planned_network_held_elsewhere_is_refused(self):
        self.a.reserve_networks("demo-other", **POOL)
        with self.assertRaisesRegex(AllocationError, "reserved by deployment demo-other"):
            self.a.reserve_networks("demo-mine", planned_service="10.20.0.0/24", planned_tunnels=TUNNELS[5:7], **POOL)
        with self.assertRaisesRegex(AllocationError, "Tunnel CIDR .* reserved by deployment demo-other"):
            self.a.reserve_networks("demo-mine", planned_service="10.20.9.0/24", planned_tunnels=TUNNELS[:2], **POOL)

    def test_plan_lease_expires_but_a_real_deployment_does_not(self):
        self.a.reserve_networks("demo-plan", lease=True, **POOL)
        with mock.patch.object(demo_allocator, "_now", lambda: time.time() + 25 * 3600):
            self.assertEqual(self.a.reserve_networks("demo-next", **POOL)[0], "10.20.0.0/24")   # lease expired: reusable
        self.a.reserve_networks("demo-real", **{**POOL, "aws_service": {"10.20.0.0/24"}})
        with mock.patch.object(demo_allocator, "_now", lambda: time.time() + 400 * 24 * 3600):
            self.assertNotEqual(self.a.reserve_networks("demo-later", **POOL)[0], "10.20.1.0/24")

    def test_plan_becomes_permanent_when_deployed(self):
        self.a.reserve_networks("demo-1", lease=True, **POOL)
        self.a.reserve_networks("demo-1", planned_service="10.20.0.0/24", planned_tunnels=TUNNELS[:2], **POOL)
        self.assertEqual({r["state"] for r in self.a.rows() if r["owner"] == "demo-1"}, {"reserved"})

    def test_release_frees_only_after_it_is_called(self):
        self.a.reserve_networks("demo-1", **POOL)
        self.assertEqual(self.a.reserve_networks("demo-2", **POOL)[0], "10.20.1.0/24")
        self.assertEqual(self.a.release("demo-1"), 3)
        self.assertEqual(self.a.reserve_networks("demo-3", **POOL)[0], "10.20.0.0/24")

    def test_exhaustion_is_a_clear_error(self):
        with self.assertRaisesRegex(AllocationError, "No free service network"):
            self.a.reserve_networks("demo-1", **{**POOL, "pool": "10.20.0.0/24", "aws_service": {"10.20.0.0/24"}})

    def test_mac_prefixes_are_unique_and_stable(self):
        seen = {self.a.mac_prefix(f"rt-{i}") for i in range(50)}
        self.assertEqual(len(seen), 50)
        self.assertEqual(self.a.mac_prefix("rt-3"), self.a.mac_prefix("rt-3"))
        self.assertTrue(all(p.startswith("02:") for p in seen))

    def test_dhcp_lock_is_exclusive(self):
        other = Allocator(self.path)
        with self.a.dhcp_lock():
            with self.assertRaisesRegex(AllocationError, "Another runtime"):
                with other.dhcp_lock(timeout=0.3):
                    pass
        with other.dhcp_lock(timeout=0.3):
            pass

    def test_no_registry_means_previous_behaviour(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(demo_allocator.ENV, None)
            self.assertIsNone(demo_allocator.get())
            with demo_allocator.dhcp_lock():
                pass


TOOL = Path(__file__).resolve().parents[1] / "backend" / "deployment" / "demo_tool.py"
try:
    import fcntl  # noqa: F401
    import botocore  # noqa: F401
    HAVE_ENGINE = True
except ImportError:  # pragma: no cover
    HAVE_ENGINE = False


@unittest.skipUnless(HAVE_ENGINE, "demo_tool requires fcntl/botocore (Linux runtime)")
class EngineUsesRegistry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.cwd = os.getcwd(); os.chdir(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"INFOBLOX_API_KEY": "test-key-not-real",
                                                demo_allocator.ENV: str(Path(self.tmp.name) / "reg" / "allocations.db")}); self.env.start()
        spec = importlib.util.spec_from_file_location("demo_tool_alloc", TOOL)
        self.t = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.t)

    def tearDown(self):
        self.env.stop(); os.chdir(self.cwd); self.tmp.cleanup()

    def test_saved_plan_whose_network_another_runtime_holds_is_refused(self):
        demo_allocator.get().reserve_networks("demo-other-runtime", planned_service="10.20.9.0/24", planned_tunnels=TUNNELS[30:32], **POOL)
        Path("config.yaml").write_text("platform: {aws_region: eu-north-1, service_network_pool: {cidr: 10.20.0.0/16, prefix: 24}}\n"
                                       "infoblox: {realm: stage, service_location: 'AWS US East (N. Virginia)'}\nvpn: {}\nservices: {}\n")
        self.t.PLAN.write_text(json.dumps({"deployment_id": "demo-planned", "portal_url": "https://stage.csp.infoblox.com",
                                           "service_location": "AWS US East (N. Virginia)",
                                           "service_network": {"cidr": "10.20.9.0/24", "dns": "10.20.9.3", "neighbours": []},
                                           "tunnel_inside_cidrs": TUNNELS[40:42]}))
        p = object.__new__(self.t.Platform)
        p.cfg = {"service_network_pool": {"cidr": "10.20.0.0/16", "prefix": 24}}
        p.ec2 = types.SimpleNamespace(describe_customer_gateways=lambda **kw: {"CustomerGateways": []},
                                      describe_instances=lambda **kw: {"Reservations": []},
                                      describe_vpn_connections=lambda **kw: {"VpnConnections": []})
        p.shared = lambda dry=False: {"vpc_id": "vpc-1", "subnet_id": "s-1", "route_table_ids": ["rtb-1"]}
        self.t.Platform = lambda cfg, vpn: p
        self.t.CSP = lambda *a, **kw: self.fail("a held network must stop the run before any Infoblox call")
        with self.assertRaisesRegex(RuntimeError, "Service network 10.20.9.0/24 is reserved by deployment demo-other-runtime"):
            self.t.deploy(types.SimpleNamespace(new=False, deployment_id=None, dry_run=False, config="config.yaml"))


if __name__ == "__main__":
    unittest.main()
