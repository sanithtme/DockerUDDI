"""CSP list paths take no trailing slash.

Observed live (2026-12-18, csp.infoblox.com): GET /api/universalinfra/v1/endpoints/ returned 404 while
/api/universalinfra/v1/endpoints returned 200 with the same key. The readiness check then reported
"HTTP 404: API not available at this portal" and blocked deployment. Reads by ID keep the slash (/endpoints/<id>).
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [ROOT / "backend/deployment/demo_tool.py", ROOT / "backend/src/demo_web/app.py", ROOT / "frontend/static/app.js"]
# A universalinfra path that ends in "/" right before its closing quote or query string is a list call with a slash.
SLASH_LIST = re.compile(r"/api/universalinfra/v1/[a-z_/]+/(?=['\"?])")


class ListPaths(unittest.TestCase):
    def test_no_trailing_slash_on_list_calls(self):
        for src in SOURCES:
            text = src.read_text(encoding="utf-8")
            hits = [m.group(0) for m in SLASH_LIST.finditer(text)
                    if not text[m.end():m.end() + 2].startswith(("'+", '"+'))]   # '/endpoints/'+id is a read by ID
            self.assertEqual(hits, [], f"{src.name}: {hits}")

    def test_reads_by_id_keep_the_slash(self):
        text = (ROOT / "backend/deployment/demo_tool.py").read_text(encoding="utf-8")
        self.assertIn("'/api/universalinfra/v1/endpoints/'+", text)


if __name__ == "__main__":
    unittest.main()
