"""Infoblox account behind an API key: GET /api/atcfw/v1/account.

The SE no longer types a customer name: the workspace is labelled with the account the key belongs to. Only the
account name and ID are kept (in memory, in <workspace>/account.json and in the Workspace Manager registry); the raw
response body is never stored or printed. The response shape is not confirmed against a published contract, so
parse() accepts the object at the top level or under "result"/"results" and the usual name/ID field spellings.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ACCOUNT_PATH = '/api/atcfw/v1/account'
FILE = 'account.json'
NAME_KEYS = ('name', 'account_name', 'company_name', 'display_name')
ID_KEYS = ('id', 'account_id', 'csp_id', 'ophid')


class AccountError(Exception):
    """kind: 'unauthorized' (401: the key is wrong), 'forbidden' (403: key works but lacks the role),
    'unavailable' (network, 5xx, unexpected body)."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def _clean(v, limit=120):
    if v is None or isinstance(v, (dict, list, bool)):
        return ''
    s = ''.join(ch for ch in str(v) if ch.isprintable()).strip()
    return s[:limit]


def parse(data):
    """{'name','id'} from an account response, or None when no name or ID can be found."""
    obj = data
    for _ in range(2):   # unwrap {"result": {...}} or {"results": [{...}]}
        if isinstance(obj, dict) and isinstance(obj.get('result'), (dict, list)):
            obj = obj['result']
        elif isinstance(obj, dict) and isinstance(obj.get('results'), (dict, list)):
            obj = obj['results']
        if isinstance(obj, list):
            obj = obj[0] if len(obj) == 1 else None
    if not isinstance(obj, dict):
        return None
    name = next((_clean(obj.get(k)) for k in NAME_KEYS if _clean(obj.get(k))), '')
    ident = next((_clean(obj.get(k), 64) for k in ID_KEYS if _clean(obj.get(k), 64)), '')
    return {'name': name, 'id': ident} if (name or ident) else None


def fetch(base_url, api_key, session=None, timeout=20):
    """The account for this key on this portal. Raises AccountError; never includes the response body."""
    if session is None:
        import requests as session
    if not base_url:
        raise AccountError('unavailable', 'The workspace portal is not configured')
    url = base_url.rstrip('/') + ACCOUNT_PATH
    try:
        r = session.get(url, headers={'Authorization': f'Token {api_key}', 'Accept': 'application/json'},
                        timeout=timeout, allow_redirects=False)
    except Exception as e:   # requests.RequestException and friends; the message has no key
        raise AccountError('unavailable', f'Could not reach the portal for account details ({type(e).__name__})')
    code = getattr(r, 'status_code', 0)
    if code == 401:
        raise AccountError('unauthorized', 'The portal did not accept the API key (HTTP 401)')
    if code == 403:
        raise AccountError('forbidden', 'The API key works but may not read account details (HTTP 403). '
                                        'The workspace stays unlabelled; enter a label by hand if you need one.')
    if code != 200:
        raise AccountError('unavailable', f'Account lookup returned HTTP {code}')
    try:
        acct = parse(r.json())
    except ValueError:
        acct = None
    if not acct:
        raise AccountError('unavailable', 'Account lookup returned no account name or ID')
    return acct


def label(acct):
    """Text shown for an account: its name, else its ID."""
    if not acct:
        return ''
    return acct.get('name') or acct.get('id') or ''


def save(workspace, acct, now=None):
    """Record the account (name and ID only) in the workspace, mode 0600. Returns the stored dict."""
    rec = {'name': _clean(acct.get('name')), 'id': _clean(acct.get('id'), 64),
           'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now or time.time()))}
    p = Path(workspace) / FILE
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(rec) + '\n', encoding='utf-8')
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return rec


def load(workspace):
    """The recorded account of a workspace, or None."""
    try:
        d = json.loads((Path(workspace) / FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    out = {'name': _clean(d.get('name')), 'id': _clean(d.get('id'), 64), 'checked_at': _clean(d.get('checked_at'), 32)}
    return out if (out['name'] or out['id']) else None
