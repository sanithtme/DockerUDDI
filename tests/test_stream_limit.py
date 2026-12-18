"""The full demo fits its IP streams to safety.max_assets_per_run instead of failing.

Observed live 2026-12-18: 500 assets gave 727 IP streams (assets with several addresses), so `demo traffic` failed
Normal DNS and skipped every Threat Defense scenario."""
import unittest

from generators.dns import expand_ip_streams, fit_to_stream_limit
from helpers import make_asset


def multi(i, extra):
    ip = f"10.1.{i // 200}.{i % 200 + 1}"
    return make_asset(i, ip=ip, ipv4=ip, ips=[ip] + [f"10.{9 + k}.{i // 200}.{i % 200 + 1}" for k in range(extra)])


class FitStreams(unittest.TestCase):
    def test_under_the_cap_is_unchanged(self):
        assets = [multi(i, 1) for i in range(10)]
        out, left = fit_to_stream_limit(assets, 500)
        self.assertIs(out, assets); self.assertEqual(left, 0)

    def test_over_the_cap_keeps_every_device_first(self):
        assets = [multi(i, 1) for i in range(300)]          # 600 streams
        out, left = fit_to_stream_limit(assets, 500)
        self.assertEqual((len(out), left), (500, 100))
        self.assertEqual(len(expand_ip_streams(out)), 500)  # stays within the cap
        self.assertEqual({a.asset_id for a in out[:300]}, {a.asset_id for a in assets})   # all 300 devices present
        self.assertTrue(all(len(a.ips) == 1 for a in out))

    def test_more_devices_than_the_cap(self):
        assets = [multi(i, 0) for i in range(727)]
        out, left = fit_to_stream_limit(assets, 500)
        self.assertEqual((len(out), left), (500, 227))

    def test_shared_addresses_count_once(self):
        a, b = make_asset(1), make_asset(2, ip="10.20.30.101", ipv4="10.20.30.101")   # same IP
        out, left = fit_to_stream_limit([a, b, make_asset(3)], 1)
        self.assertEqual((len(out), left), (1, 1))


if __name__ == "__main__":
    unittest.main()
