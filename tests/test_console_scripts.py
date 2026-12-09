"""Console scripts documented in README/docs must be declared in pyproject.toml and resolve to callables."""
import importlib
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None


def _scripts():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if tomllib:
        return tomllib.loads(text)["project"]["scripts"]
    section = text.split("[project.scripts]", 1)[1].split("\n[", 1)[0]
    out = {}
    for line in section.strip().splitlines():
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"')
    return out


class ConsoleScriptsTest(unittest.TestCase):
    def test_documented_commands_are_declared(self):
        scripts = _scripts()
        self.assertEqual(scripts.get("demo"), "demo_launcher:main")
        self.assertEqual(scripts.get("demo-portal"), "workspace_web_launcher:main")
        self.assertEqual(scripts.get("demo-workspace"), "demo_workspace_launcher:main")

    def test_entry_points_resolve(self):
        for target in _scripts().values():
            mod, func = target.split(":")
            self.assertTrue(callable(getattr(importlib.import_module(mod), func)), target)


if __name__ == "__main__":
    unittest.main()
