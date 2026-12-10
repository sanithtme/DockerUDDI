"""Administrator-maintained NIOS-XaaS service locations per Infoblox realm.

The Infoblox realm (which portal) and the NIOS-XaaS service location (where the service runs) are independent. No
verified catalogue API for supported service locations exists in this codebase, and the Infoblox documentation points
to status.infoblox.com instead of publishing a fixed list (locations can be added on request). So the allowed values
come from an administrator-maintained file, ``config/service_locations.yaml`` (override the path with
INFOBLOX_DEMO_LOCATIONS).

Rules:
- A realm with a non-empty list accepts only those exact names.
- A realm with an empty or missing list accepts any name, flagged as unvalidated in the GUI.
- The list is only as good as its maintainer: a name in it can still be refused by the portal.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

FILE = Path(os.environ.get('INFOBLOX_DEMO_LOCATIONS', str(Path(__file__).resolve().parents[2] / 'config' / 'service_locations.yaml')))


def load(path=None):
    """{realm: [location, ...]} from the administrator file; {} if the file is absent."""
    p = Path(path or FILE)
    try:
        data = yaml.safe_load(p.read_text(encoding='utf-8')) or {}
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f'{p} must map realm keys to lists of service location names')
    out = {}
    for realm, names in data.items():
        if names is None:
            names = []
        if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
            raise ValueError(f'{p}: {realm} must be a list of service location names')
        out[str(realm)] = [n.strip() for n in names]
    return out


def choices(realm, path=None):
    return list(load(path).get(realm or '', []))


def check(realm, value, path=None):
    """The location name, or ValueError if the realm has a list and the name is not in it."""
    value = (value or '').strip()
    if not value:
        raise ValueError('infoblox.service_location is required')
    allowed = choices(realm, path)
    if allowed and value not in allowed:
        raise ValueError(f"Service location {value!r} is not in the administrator's list for this realm "
                         f"({', '.join(allowed)}). Ask the controller administrator to add it to config/service_locations.yaml.")
    return value


def default(realm, current=None, path=None):
    """Location a fresh config should use: the current one if allowed, else the realm's first listed name."""
    allowed = choices(realm, path)
    if not allowed or (current and current in allowed):
        return current
    return allowed[0]


# Checkpoint fields that prove something was created (or may have been) in Infoblox or AWS.
_CREATED_FIELDS=('csp_create_posted_at','csp_created','csp_endpoint_id','csp_universal_service_id','csp_access_location_id',
                 'customer_gateway_ids','vpn_connection_ids','client_instance_id','vgw_id')

def untouched(state):
    """True when a recorded deployment never created anything remotely: still 'planned', no CSP CREATE recorded
    and no AWS resource IDs. Only then may its service location change (for example after the portal rejected the
    first one with HTTP 400); once anything may exist, the location is part of its footprint."""
    if not state or state.get('phase')!='planned': return False
    return not any(state.get(k) for k in _CREATED_FIELDS)
