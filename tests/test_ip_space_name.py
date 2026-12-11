"""Each deployment's DHCP IP space is named after its deployment ID, without a doubled 'demo-' prefix."""
import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


class IpSpaceName(unittest.TestCase):
    def test_name(self):
        ud = importlib.import_module("unified_demo")
        self.assertEqual(ud.ip_space_name("demo-20261210-143817-3b1f8e"), "demo-20261210-143817-3b1f8e")
        self.assertEqual(ud.ip_space_name("legacy1"), "demo-legacy1")


if __name__ == "__main__":
    unittest.main()
