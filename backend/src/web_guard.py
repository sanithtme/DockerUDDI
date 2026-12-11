"""Request guards shared by the Workspace Manager (workspace_web) and the in-container Demo Center (demo_web).

Both servers bind to loopback and are reached through SSM port forwarding, so the threats are other web pages open
in the SE's browser, not remote hosts:

- Cross-site request forgery: a page on any site can send a "simple" POST (text/plain, no custom headers) to
  127.0.0.1 without a CORS preflight. Every POST must therefore carry ``X-Infoblox-Demo``. A browser only sends a
  custom header cross-origin after a preflight, and these servers never answer one, so a foreign page cannot.
- DNS rebinding: a foreign hostname resolving to 127.0.0.1 would make the page same-origin. The Host header must be a
  loopback name (any port, because SSM forwarding may use a different local port), and an Origin header, when sent,
  must be loopback too.

Extra hostnames (for the INFOBLOX_DEMO_ALLOW_REMOTE_WEB deployments behind an authenticating proxy) can be allowed with
INFOBLOX_DEMO_WEB_ALLOWED_HOSTS=host1,host2.

This is not authentication: any local user who can reach the port can still send these headers. Per-SE
authentication needs the broker described in docs/ARCHITECTURE_ALIGNMENT_v1.3.0.md.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

HEADER = 'X-Infoblox-Demo'                 # required on every POST (any non-empty value)
RUNTIME_HEADER = 'X-Infoblox-Demo-Runtime'  # sent by the Workspace Manager: the runtime it expects to reach
RUNTIME_TOKEN_HEADER = 'X-Infoblox-Demo-Runtime-Token'  # Workspace Manager -> container secret
CODE_HEADER = 'X-Infoblox-Demo-Code'        # browser -> Workspace Manager: the workspace's access code
CODES_HEADER = 'X-Infoblox-Demo-Codes'      # browser -> Workspace Manager: JSON {workspace: code} for the list
ADMIN_CODE_HEADER = 'X-Infoblox-Demo-Admin-Code'  # browser -> Workspace Manager: the administrator code (local mode)
ADMIN_HEADER = 'X-Infoblox-Demo-Admin'      # Workspace Manager -> container: "1" for an administrator request; the
                                            # container trusts it only together with its runtime token
LOOPBACK = frozenset({'127.0.0.1', 'localhost', '::1'})


def allowed_hosts():
    extra = {h.strip().lower() for h in os.environ.get('INFOBLOX_DEMO_WEB_ALLOWED_HOSTS', '').split(',') if h.strip()}
    return LOOPBACK | extra


def _hostname(value):
    """Hostname of a Host header ("localhost:9000", "[::1]:8787") or an Origin URL; '' if unparsable."""
    value = (value or '').strip()
    if not value:
        return ''
    try:
        return (urlsplit(value if '//' in value else '//' + value).hostname or '').lower()
    except ValueError:
        return ''


def rejection(headers, method):
    """Reason to refuse a request, or None. ``headers`` is the handler's ``self.headers``."""
    allowed = allowed_hosts()
    if _hostname(headers.get('Host')) not in allowed:
        return 'Host not allowed: open the Demo Center through localhost (SSM port forwarding)'
    origin = headers.get('Origin')
    if origin and origin != 'null' and _hostname(origin) not in allowed:
        return 'Cross-origin request refused'
    if origin == 'null' and method == 'POST':
        return 'Cross-origin request refused'
    if method == 'POST':
        if not headers.get(HEADER):
            return f'Missing {HEADER} header: requests must come from the Demo Center'
        ctype = (headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if int(headers.get('Content-Length') or 0) and ctype != 'application/json':
            return 'Content-Type must be application/json'
    return None
