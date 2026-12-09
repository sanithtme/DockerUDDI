"""Canonical Infoblox Portal (CSP) realm selection.

Every unified API call (provisioning, readiness probes, Asset Insights, TIDE, DDI zones/IPAM) uses the
single portal URL resolved here. Hostnames are the customer-facing realm endpoints published in the
Infoblox documentation (US csp.infoblox.com, EU csp.eu.infoblox.com, AU csp.au.infoblox.com) plus the
internal Stage portal. Only these exact HTTPS URLs are accepted.
"""
import os
import urllib.request

REALMS = {
    'us': 'https://csp.infoblox.com',
    'eu': 'https://csp.eu.infoblox.com',
    'au': 'https://csp.au.infoblox.com',
    'stage': 'https://stage.csp.infoblox.com',
}
LABELS = {'us': 'US', 'eu': 'EU', 'au': 'Sydney', 'stage': 'Stage'}
DEFAULT = 'us'                    # legacy configs without a realm default to US; legacy checkpoints are UNKNOWN REALM (see check_state)
ENV = 'INFOBLOX_DEMO_REALM'       # realm pinned to a runtime by the installer / workspace portal


def realm_for_url(url):
    """Realm key for a canonical portal URL, or None."""
    url = (url or '').rstrip('/')
    return next((k for k, v in REALMS.items() if v == url), None)


def portal(cfg):
    """Canonical portal URL for an `infoblox:` config section. Rejects unknown or inconsistent values."""
    cfg = cfg or {}
    realm = cfg.get('realm')
    if realm is not None and realm not in REALMS:
        raise RuntimeError(f'Unknown Infoblox realm {realm!r}; expected one of {", ".join(REALMS)}')
    url = (cfg.get('base_url') or REALMS[realm or DEFAULT]).rstrip('/')
    if url not in REALMS.values():
        raise RuntimeError(f'Infoblox base_url {url!r} is not a supported portal ({", ".join(REALMS.values())})')
    if realm and REALMS[realm] != url:
        raise RuntimeError(f'Inconsistent Infoblox configuration: realm {realm!r} expects {REALMS[realm]} but base_url is {url}')
    return url


def pinned_realm():
    """Realm the runtime was installed for (INFOBLOX_DEMO_REALM), or None. Invalid values are an error."""
    realm = os.environ.get(ENV) or None
    if realm and realm not in REALMS:
        raise RuntimeError(f'{ENV}={realm!r} is not a supported realm ({", ".join(REALMS)})')
    return realm


def check_runtime(cfg):
    """Portal URL for cfg, refusing a config that differs from the runtime's pinned realm."""
    url = portal(cfg)
    realm = pinned_realm()
    if realm and REALMS[realm] != url:
        raise RuntimeError(f'Runtime realm mismatch: this runtime was installed for {LABELS[realm]} ({REALMS[realm]}) '
                           f'but config.yaml points at {url}. Restore the original portal configuration.')
    return url


def check_state(cfg, state):
    """Portal URL for cfg, refusing to act on a deployment/plan created against a different portal."""
    url = portal(cfg)
    if state:
        if not state.get('portal_url'):
            who = state.get('deployment_id') or 'saved plan'
            raise RuntimeError(f'UNKNOWN REALM: {who} predates realm metadata, so the portal it belongs to is not recorded. '
                               f'Verify and record it with: demo migrate-realm --deployment-id {who}  (checks that the deployment\'s '
                               'NIOS-XaaS service exists in this workspace\'s portal). No changes were made.')
        saved = state['portal_url'].rstrip('/')
        if saved != url:
            who = state.get('deployment_id') or 'saved plan'
            raise RuntimeError(f'Deployment realm mismatch: {who} was created against {saved} but config.yaml points at {url}. '
                               'Restore the original portal configuration; no changes were made.')
    return url


def describe(url):
    """{'realm','label','url'} for display."""
    k = realm_for_url(url)
    return {'realm': k, 'label': LABELS.get(k, 'Custom'), 'url': url}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so an API key is never replayed to another host."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_no_redirect(req, timeout, context):
    return urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context)).open(req, timeout=timeout)
