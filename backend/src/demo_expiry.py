#!/usr/bin/env python3
"""Host-level 10-day expiry report for every demo deployment on this controller (standard library only).

Runs from a systemd timer (see deploy/systemd/), independent of any SE's browser, shell or container. It scans every
runtime workspace under the configured roots, classifies each deployment that still owns cloud resources, and writes
``<shared>/expiry-report.json``. Every runtime container mounts that directory at ``/registry``, so the Demo Center can
show the result.

Classification: ``active``, ``due-soon`` (within 48 hours), ``expired``, or ``unknown-expiry`` (no created_at).

It deletes nothing. Automatic cleanup stays disabled until the CSP deletion contract and AWS ownership checks are
validated live, and unattended Infoblox deletion needs an approved service credential (see docs/EXPIRY_AND_CLEANUP.md).

Environment:
  INFOBLOX_DEMO_EXPIRY_ROOTS  colon-separated users directories
                              (default: /var/lib/infoblox-nios-xaas-demo-mvp/users:/var/lib/infoblox-nios-xaas-demo/users)
  INFOBLOX_DEMO_SHARED_DIR    shared directory for the report (default /var/lib/infoblox-nios-xaas-demo-shared)
  INFOBLOX_DEMO_LIFETIME_DAYS default lifetime for records without expires_at (default 30)
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import sys
import time
from pathlib import Path

DEFAULT_ROOTS = '/var/lib/infoblox-nios-xaas-demo-mvp/users:/var/lib/infoblox-nios-xaas-demo/users'
DUE_SOON = 48 * 3600
DEFAULT_LIFETIME_DAYS = 30     # platform.lifetime_days default (was 10 until 2026-12-16)
EXTENSION_DAYS = 20            # platform.extension_days default: one extension per deployment
DONE = {'cleaned'}


def _ts(iso):
    try:
        return calendar.timegm(time.strptime(iso, '%Y-%m-%dT%H:%M:%SZ'))
    except (TypeError, ValueError):
        return None


def _iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def expiry_of(state, lifetime_days=DEFAULT_LIFETIME_DAYS):
    """Expiry time (epoch) of a checkpoint: expires_at, else created_at + lifetime; None if neither is known."""
    t = _ts(state.get('expires_at'))
    if t:
        return t
    c = _ts(state.get('created_at'))
    return c + lifetime_days * 86400 if c else None


def classify(state, now, lifetime_days=DEFAULT_LIFETIME_DAYS):
    exp = expiry_of(state, lifetime_days)
    if exp is None:
        return 'unknown-expiry', None
    if now >= exp:
        return 'expired', exp
    return ('due-soon' if exp - now <= DUE_SOON else 'active'), exp


def scan(roots, now=None, lifetime_days=DEFAULT_LIFETIME_DAYS):
    now = now or time.time(); out = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for ws in sorted(p for p in root.iterdir() if p.is_dir()):
            sd = ws / 'deployment' / 'deployment-state'
            if not sd.is_dir():
                continue
            for f in sorted(sd.glob('*.json')):
                try:
                    st = json.loads(f.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    out.append({'runtime': ws.name, 'deployment_id': f.stem, 'status': 'unreadable', 'checkpoint': str(f)}); continue
                if st.get('phase') in DONE:
                    continue
                status, exp = classify(st, now, lifetime_days)
                out.append({'runtime': ws.name, 'deployment_id': st.get('deployment_id') or f.stem, 'phase': st.get('phase'),
                            'portal_url': st.get('portal_url'), 'created_at': st.get('created_at'),
                            'expires_at': _iso(exp) if exp else None, 'status': status,
                            'hours_left': round((exp - now) / 3600, 1) if exp else None})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog='demo-expiry', description='Report demo deployments past (or near) their lifetime. Deletes nothing.')
    ap.add_argument('--json', action='store_true', help='print the report as JSON')
    ap.add_argument('--no-write', action='store_true', help='do not write <shared>/expiry-report.json')
    a = ap.parse_args(argv)
    roots = [r for r in os.environ.get('INFOBLOX_DEMO_EXPIRY_ROOTS', DEFAULT_ROOTS).split(':') if r]
    lifetime = int(os.environ.get('INFOBLOX_DEMO_LIFETIME_DAYS', str(DEFAULT_LIFETIME_DAYS)))
    now = time.time(); rows = scan(roots, now, lifetime)
    report = {'generated_at': _iso(now), 'lifetime_days': lifetime, 'cleanup': 'disabled (report only)', 'deployments': rows}
    if not a.no_write:
        shared = Path(os.environ.get('INFOBLOX_DEMO_SHARED_DIR', '/var/lib/infoblox-nios-xaas-demo-shared'))
        shared.mkdir(parents=True, exist_ok=True)
        tmp = shared / 'expiry-report.json.tmp'
        tmp.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8'); os.chmod(tmp, 0o600); os.replace(tmp, shared / 'expiry-report.json')
    if a.json:
        print(json.dumps(report, indent=2))
    else:
        due = [r for r in rows if r['status'] in ('expired', 'due-soon', 'unknown-expiry', 'unreadable')]
        print(f"{len(rows)} deployment(s) still own cloud resources; {len(due)} need attention (cleanup is report-only).")
        for r in due:
            print(f"  {r['status']:15} {r['runtime']}/{r['deployment_id']}  expires {r.get('expires_at') or '?'}  phase {r.get('phase')}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
