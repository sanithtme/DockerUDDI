"""Verified user identity for the Workspace Manager published through AWS Verified Access (OIDC trust provider, Okta).

Verified Access authenticates every request at the edge and adds ``x-amzn-ava-user-context``: an ES384-signed JWT whose
header names the signing instance (``signer``) and the public key (``kid``). Per the AWS Verified Access user guide
("Pass user claims"), a backend must verify the signature and that ``signer`` is the expected instance before using any
claim; ``sub`` identifies the user. Public keys come from
``https://public-keys.prod.verified-access.<region>.amazonaws.com/<kid>``.

Enabled with INFOBLOX_DEMO_AUTH=verified-access and INFOBLOX_DEMO_VA_INSTANCE_ARN. Optional:
INFOBLOX_DEMO_SSO_EMAIL_DOMAINS (comma list, e.g. infoblox.com) and INFOBLOX_DEMO_SSO_ADMINS (comma list of emails that
may open every workspace). Needs the optional dependency: python -m pip install -e ".[sso]".

Never trusted: an unsigned header, another instance's signature, a key ID that is not a plain identifier (the key URL
is built only from the configured region and a validated ID), or an expired header.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time

import requests

HEADER = 'x-amzn-ava-user-context'
_ARN = re.compile(r'^arn:aws:ec2:([a-z0-9-]+):\d{12}:verified-access-instance/vai-[0-9a-f]+$')
_KID = re.compile(r'^[A-Za-z0-9-]{8,128}$')
LEEWAY = 30
_keys: dict = {}
_lock = threading.Lock()


class Denied(Exception):
    """The request carries no usable verified identity."""


def _csv(value):
    return frozenset(x.strip().lower() for x in (value or '').split(',') if x.strip())


def settings(env=None):
    """None when SSO is off; otherwise the validated configuration. Raises on a half-configured setup."""
    env = os.environ if env is None else env
    mode = (env.get('INFOBLOX_DEMO_AUTH') or '').strip().lower()
    if mode in ('', 'none'):
        return None
    if mode != 'verified-access':
        raise RuntimeError("INFOBLOX_DEMO_AUTH must be 'verified-access' or unset")
    signer = (env.get('INFOBLOX_DEMO_VA_INSTANCE_ARN') or '').strip()
    m = _ARN.match(signer)
    if not m:
        raise RuntimeError('INFOBLOX_DEMO_VA_INSTANCE_ARN must be the Verified Access instance ARN '
                           '(arn:aws:ec2:<region>:<account>:verified-access-instance/vai-...)')
    try:
        import jwt  # noqa: F401
        from cryptography.hazmat.primitives.asymmetric import ec  # noqa: F401
    except ImportError as e:
        raise RuntimeError('Verified Access sign-in needs PyJWT with cryptography: python -m pip install -e ".[sso]"') from e
    return {'signer': signer, 'region': m.group(1), 'domains': _csv(env.get('INFOBLOX_DEMO_SSO_EMAIL_DOMAINS')),
            'admins': _csv(env.get('INFOBLOX_DEMO_SSO_ADMINS'))}


def _b64json(segment):
    return json.loads(base64.urlsafe_b64decode(segment + '=' * (-len(segment) % 4)))


def _public_key(region, kid):
    with _lock:
        key = _keys.get((region, kid))
    if key:
        return key
    r = requests.get(f'https://public-keys.prod.verified-access.{region}.amazonaws.com/{kid}', timeout=5, allow_redirects=False)
    if r.status_code != 200 or not r.text.strip():
        raise Denied(f'Verified Access public key not available (HTTP {r.status_code})')
    with _lock:
        _keys[(region, kid)] = r.text
    return r.text


def verify(token, cfg, now=None):
    """The verified user {'sub', 'email', 'admin'} from an x-amzn-ava-user-context value, or Denied."""
    import jwt
    if not token:
        raise Denied('Sign in through the Demo Center URL (no Verified Access identity on this request)')
    parts = token.split('.')
    try:
        if len(parts) != 3:
            raise ValueError
        head = _b64json(parts[0])
    except (ValueError, TypeError):
        raise Denied('Malformed Verified Access identity') from None
    if head.get('alg') != 'ES384':
        raise Denied('Unexpected identity signature algorithm')
    if head.get('signer') != cfg['signer']:
        raise Denied('Identity was not signed by this Demo Center\'s Verified Access instance')
    kid = str(head.get('kid') or '')
    if not _KID.match(kid):
        raise Denied('Malformed identity key ID')
    exp = head.get('exp')
    if isinstance(exp, (int, float)) and exp < (now or time.time()) - LEEWAY:
        raise Denied('Verified Access identity expired; reload the page')
    try:
        claims = jwt.decode(token, _public_key(cfg['region'], kid), algorithms=['ES384'], leeway=LEEWAY,
                            options={'verify_aud': False})
    except jwt.PyJWTError as e:
        raise Denied(f'Identity signature check failed ({type(e).__name__})') from None
    sub = str(claims.get('sub') or (claims.get('additional_user_context') or {}).get('sub') or '')
    email = str(claims.get('email') or '').strip().lower()
    if not sub:
        raise Denied('Verified Access identity has no subject')
    if cfg['domains'] and email.rpartition('@')[2] not in cfg['domains']:
        raise Denied('This account is not allowed to use the Demo Center')
    return {'sub': sub, 'email': email, 'admin': bool(email) and email in cfg['admins']}
