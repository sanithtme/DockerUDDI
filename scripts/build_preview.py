#!/usr/bin/env python3
"""Build frontend/preview/demo-center-preview.html: the real Demo Center UI (frontend/static) inlined with a
fake in-browser backend (frontend/preview/preview_mock.js) so it opens as one offline file. Sample data only.

Usage: python scripts/build_preview.py   (re-run after changing frontend/static)
"""
import base64
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
mock = repo / 'frontend' / 'preview' / 'preview_mock.js'
out = repo / 'frontend' / 'preview' / 'demo-center-preview.html'
st = repo / 'frontend' / 'static'
html = (st / 'index.html').read_text(encoding='utf-8')
css = (st / 'style.css').read_text(encoding='utf-8')
js = (st / 'app.js').read_text(encoding='utf-8')
mjs = mock.read_text(encoding='utf-8')
for name, text in (('app.js', js), ('mock', mjs)):
    assert '</script' not in text.lower(), name

bar_css = """
.preview-bar{position:fixed;left:14px;bottom:58px;width:260px;z-index:80;display:flex;flex-direction:column;gap:4px;padding:12px;border-radius:12px;
  background:#11161B;border:1px solid #2F3942;color:#C9D1D8;font-size:12.5px;box-shadow:0 8px 24px rgba(0,0,0,.3)}
.preview-bar b{color:var(--ib-green);font-size:10.5px;letter-spacing:.12em}
.preview-bar span{color:#8F9AA3;font-size:11.5px;margin-bottom:4px}
.preview-bar a{color:#DDE3E8;text-decoration:none;padding:6px 10px;border-radius:8px}
.preview-bar a:hover{background:#2B333B}
.preview-bar a.on{background:var(--ib-green);color:var(--ib-black);font-weight:600}
.rail-foot{display:none}
@media (max-width:900px){.preview-bar{left:8px;right:8px;width:auto;bottom:auto;top:118px;flex-direction:row;flex-wrap:wrap;align-items:center}.preview-bar span{display:none}}
"""
fav = base64.b64encode((st / 'favicon.svg').read_bytes()).decode()

def swap(old, new):
    global html
    assert html.count(old) == 1, old
    html = html.replace(old, new)

swap('<title>NIOS-XaaS Demo Center</title>', '<title>NIOS-XaaS Demo Center (preview)</title>'
     '<meta name="claude:search" content="An offline, clickable preview of the NIOS-XaaS Demo Center, a step-by-step web console for '
     'sales engineers. It walks through installing a workspace, validating an API key, setting parameters, provisioning, status, '
     'device discovery, services and traffic, using sample data and a simulated backend. Looks like an admin dashboard with a step rail.">')
swap('<link rel="icon" href="favicon.svg" type="image/svg+xml">', f'<link rel="icon" href="data:image/svg+xml;base64,{fav}" type="image/svg+xml">')
swap('<link rel="stylesheet" href="style.css">', f'<style>\n{css}\n{bar_css}</style>')
swap('<script src="app.js"></script>', f'<script>\n{mjs}\n</script>\n<script>\n{js}\n</script>')
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(html, encoding='utf-8', newline='\n')
print(f'{out.relative_to(repo)} ({out.stat().st_size // 1024} KB)')
