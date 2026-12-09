import importlib.util
from pathlib import Path
import pytest
from demo_realm import REALMS, LABELS, portal, check_state, check_runtime, realm_for_url

# Customer-facing realm portals per the Infoblox documentation / engineering endpoint inventory.
EXPECTED = {'us': 'https://csp.infoblox.com', 'eu': 'https://csp.eu.infoblox.com',
            'au': 'https://csp.au.infoblox.com', 'stage': 'https://stage.csp.infoblox.com'}


def test_realm_table():
    assert REALMS == EXPECTED
    assert LABELS == {'us': 'US', 'eu': 'EU', 'au': 'Sydney', 'stage': 'Stage'}


@pytest.mark.parametrize('realm,url', REALMS.items())
def test_realm(realm, url):
    assert portal({'realm': realm, 'base_url': url}) == url
    assert portal({'realm': realm}) == url
    assert portal({'base_url': url + '/'}) == url
    assert check_state({'realm': realm}, {'portal_url': url}) == url
    assert realm_for_url(url) == realm


def test_reject_wrong_realm():
    with pytest.raises(RuntimeError): portal({'realm': 'stage', 'base_url': REALMS['us']})
    with pytest.raises(RuntimeError): portal({'realm': 'apac'})
    with pytest.raises(RuntimeError): portal({'base_url': 'https://eu.csp.infoblox.com'})
    with pytest.raises(RuntimeError): portal({'base_url': 'http://csp.infoblox.com'})
    # A legacy record (no portal_url) is UNKNOWN REALM in every realm until verified with demo migrate-realm.
    for cfg in ({'realm': 'stage'}, {}):
        with pytest.raises(RuntimeError, match='UNKNOWN REALM'): check_state(cfg, {'deployment_id': 'legacy'})


def test_runtime_pin(monkeypatch):
    monkeypatch.setenv('INFOBLOX_DEMO_REALM', 'eu')
    assert check_runtime({'realm': 'eu'}) == REALMS['eu']
    with pytest.raises(RuntimeError, match='Runtime realm mismatch'): check_runtime({'realm': 'us'})
    monkeypatch.setenv('INFOBLOX_DEMO_REALM', 'mars')
    with pytest.raises(RuntimeError): check_runtime({'realm': 'us'})


def test_discovery(monkeypatch):
    pytest.importorskip('fcntl')
    spec = importlib.util.spec_from_file_location('engine', Path(__file__).resolve().parents[1] / 'backend/deployment/demo_tool.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    monkeypatch.setenv('INFOBLOX_API_KEY', 'dummy-test-only')
    c = m.CSP({'realm': 'stage'}, 'demo-test')
    assert c.base == REALMS['stage']
    old = {'name': 'Infoblox-Sales-old-Endpoint', 'id': 'old'}
    own = {'name': m.ownership_name('demo-test'), 'id': 'new', 'cnames': ['a', 'b']}
    c.get = lambda path: {'results': [old, own]} if 'endpoints' in path else {'results': [{'name': 'Infoblox-Sales-demo-test-SITE', 'endpoint_id': 'new'}]}
    assert c.discover()[0] == own
    c.get = lambda path: {'result': old}
    with pytest.raises(m.Missing): c.discover()
