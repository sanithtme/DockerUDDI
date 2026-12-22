#!/usr/bin/env python3
"""Build frontend/preview/demo-center-preview.html: the real Demo Center UI (frontend/static) inlined with a
fake in-browser backend (frontend/preview/preview_mock.js) so it opens as one offline file. Sample data only.

Usage: python scripts/build_preview.py   (re-run after changing frontend/static)
"""
import base64, json
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
mock = repo / 'frontend' / 'preview' / 'preview_mock.js'
out = repo / 'frontend' / 'preview' / 'demo-center-preview.html'
st = repo / 'frontend' / 'static'
html = (st / 'index.html').read_text(encoding='utf-8')
css = (st / 'style.css').read_text(encoding='utf-8')
js = (st / 'app.js').read_text(encoding='utf-8')
mjs = mock.read_text(encoding='utf-8')
# Universal IPAM story evidence, produced offline by the kit (scripts/build_uipam_preview_data.py); loaded before the mock.
samples = repo / 'frontend' / 'preview' / 'uipam_samples.js'
ujs = samples.read_text(encoding='utf-8') if samples.exists() else ''
# Portal screenshots for the IPAM story cards (frontend/static/ipam-<card>.png), inlined as data URIs.
# Several per card are allowed: ipam-2.2.png, ipam-2.2-2.png. Captions: frontend/static/ipam-shots.json, keyed by file stem.
notes = json.loads((st / 'ipam-shots.json').read_text(encoding='utf-8')) if (st / 'ipam-shots.json').exists() else {}
shots = {}
nkey = lambda f: (f.stem.split('-')[1], int(f.stem.split('-')[2]) if f.stem.count('-') > 1 else 1)   # 2.2 before 2.2-2
for f in sorted(st.glob('ipam-*.png'), key=nkey):
    key = f.stem[len('ipam-'):]
    shots.setdefault(key.split('-')[0], []).append({'url': 'data:image/png;base64,' + base64.b64encode(f.read_bytes()).decode(), 'note': notes.get(key, '')})
ujs += '\nwindow.IPAM_SHOTS = ' + json.dumps(shots) + ';\n'
for name, text in (('app.js', js), ('mock', mjs), ('uipam_samples.js', ujs)):
    assert '</script' not in text.lower(), name

bar_css = """
/* Preview layout: the product puts the page left and the Demo Workflow rail right; the preview adds a scenario column on the left.
   Only the scenario column is preview-specific. */
.preview-bar{position:fixed;left:0;top:60px;bottom:0;width:240px;z-index:26;display:flex;flex-direction:column;gap:4px;padding:22px 14px;
  overflow:auto;background:#11161B;border-right:1px solid #2F3942;color:#C9D1D8;font-size:12.5px}
.shell{margin-left:240px}
.console{left:240px;right:288px}
.preview-bar b{color:var(--ib-green);font-size:10.5px;letter-spacing:.12em}
.preview-bar span{color:#8F9AA3;font-size:11.5px;margin-bottom:4px}
.preview-bar a{color:#DDE3E8;text-decoration:none;padding:6px 10px;border-radius:8px}
.preview-bar a:hover{background:#2B333B}
.preview-bar a.on{background:var(--ib-green);color:var(--ib-black);font-weight:600}
.preview-bar a em{font-style:normal;display:inline-block;width:18px;color:#8F9AA3}
.preview-bar a.on em{color:var(--ib-black)}
.preview-bar a.done{color:#8F9AA3}
.preview-bar a.done::after{content:' ✓';color:var(--ib-green);font-weight:600}
.preview-bar i{font-style:normal;font-size:10.5px;letter-spacing:.08em;color:#6B7680;margin:6px 0 0 10px}
/* The rail footer's text describes the real controller, so the preview hides it but keeps the Administrator control. */
.rail-foot{font-size:0;padding:0 14px;background:none;margin-top:12px}
.rail-foot>b{display:none}
.rail-foot .admin-link,.rail-foot .admin-tag{font-size:12.5px}
@media (max-width:900px){.preview-bar{position:sticky;top:60px;bottom:auto;width:auto;flex-direction:row;flex-wrap:wrap;align-items:center;border-right:0;border-bottom:1px solid #2F3942;padding:8px 10px;z-index:21}.preview-bar span,.preview-bar i{display:none}.shell{margin-left:0;grid-template-columns:minmax(0,1fr)}.shell>.rail{order:0;border-left:0}.console{left:0;right:0}}
"""
fav = base64.b64encode((st / 'favicon.svg').read_bytes()).decode()

def swap(old, new):
    global html
    assert html.count(old) == 1, old
    html = html.replace(old, new)

swap('<title>NIOS-XaaS Demo Center</title>', '<title>NIOS-XaaS Demo Center (preview)</title>'
     '<meta name="claude:search" content="An offline, clickable preview of the NIOS-XaaS Demo Center, a step-by-step web console for '
     'sales engineers. It walks through installing a workspace, validating an API key, setting parameters, provisioning, status, '
     'device discovery, services, traffic and a Universal IPAM ownership and conflict story, using sample data and a simulated backend. Looks like an admin dashboard with a step rail.">')
swap('<link rel="icon" href="favicon.svg" type="image/svg+xml">', f'<link rel="icon" href="data:image/svg+xml;base64,{fav}" type="image/svg+xml">')
swap('<link rel="stylesheet" href="style.css">', f'<style>\n{css}\n{bar_css}</style>')
swap('<script src="app.js"></script>', f'<script>\n{ujs}\n</script>\n<script>\n{mjs}\n</script>\n<script>\n{js}\n</script>')
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(html, encoding='utf-8', newline='\n')
print(f'{out.relative_to(repo)} ({out.stat().st_size // 1024} KB)')
