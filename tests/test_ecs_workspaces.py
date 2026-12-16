"""The Workspace Manager with INFOBLOX_DEMO_RUNTIME_BACKEND=ecs: create/start/stop, the install job and the proxy use ECS
tasks on their awsvpc IP instead of Docker. Fake ECS API and fake HTTP; no Docker, AWS or CSP calls."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import demo_ecs
import demo_workspace as dw
from fake_ecs import FakeEcs

CFG = {'cluster': 'infoblox-demo', 'task_definition': 'infoblox-demo-workspace', 'subnets': ['subnet-1'],
       'security_groups': ['sg-1'], 'capacity_provider': '', 'region': ''}


class Resp:
    def __init__(self, payload, status=200):
        self.status_code, self._p, self.ok, self.text = status, payload, status < 400, json.dumps(payload)

    def json(self):
        return self._p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t = Path(self.tmp.name)
        self.ecs = FakeEcs(); self.http = []; self.job = False; self.config_exists = True
        rt = demo_ecs.EcsRuntime(client=self.ecs, cfg=dict(CFG), sleep=lambda s: None)

        def no_docker(*a, **k):
            raise AssertionError(f'docker called in ECS mode: {a}')

        def get(url, headers=None, timeout=None):
            self.http.append((url, dict(headers or {})))
            if url.endswith('/api/health'):
                return Resp({'runtime_id': self.http_runtime, 'se_identity': 'ssm-user'})
            return Resp({'job': {'running': self.job}, 'config_exists': self.config_exists})
        self.http_runtime = None
        self.patches = [mock.patch.dict(os.environ, {'INFOBLOX_DEMO_RUNTIME_BACKEND': 'ecs'}),
                        mock.patch.object(dw, 'REGISTRY', t / 'workspaces.json'), mock.patch.object(dw, 'BASE', t / 'users'),
                        mock.patch.object(dw, 'SHARED', t / 'shared'), mock.patch.object(dw, '_port_bound', lambda p: False),
                        mock.patch.object(dw, '_ecs', rt), mock.patch.object(dw.subprocess, 'run', no_docker),
                        mock.patch.object(dw.requests, 'get', get)]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in self.patches: p.stop()
        self.tmp.cleanup()

    def runs(self):
        return [c[1] for c in self.ecs.calls if isinstance(c, tuple) and c[0] == 'run_task']

    def make(self, name='acme', customer='', realm='eu'):
        self.http_runtime = name
        return dw.create(name, customer, realm=realm)


class Workspaces(Base):
    def test_create_runs_one_task_and_calls_its_ip_with_the_token(self):
        r = self.make()
        self.assertEqual(dw.backend(), 'ecs')
        self.assertEqual(r['status'], 'running'); self.assertEqual(len(self.runs()), 1)
        tok = dw.registered('acme')['runtime_token']
        url, headers = self.http[-1]
        self.assertEqual(url, 'http://10.10.1.41:8787/api/health')
        self.assertEqual(headers['Host'], '127.0.0.1:8787')
        self.assertEqual(headers['X-Infoblox-Demo-Runtime'], 'acme')
        self.assertIn(tok, headers.values())
        d = self.ecs.defs['infoblox-demo-workspace-acme'][-1]
        env = {e['name']: e['value'] for e in d['containerDefinitions'][0]['environment']}
        self.assertEqual(env['INFOBLOX_DEMO_REALM'], 'eu'); self.assertEqual(env['INFOBLOX_DEMO_RUNTIME_ID'], 'acme')
        self.assertEqual(env['INFOBLOX_DEMO_ALLOW_REMOTE_WEB'], '1')
        self.assertNotIn(tok, json.dumps(d))
        self.assertIn({'name': 'INFOBLOX_DEMO_RUNTIME_TOKEN', 'value': tok}, self.runs()[0]['overrides']['containerOverrides'][0]['environment'])

    def test_create_again_reuses_the_task_and_replaces_it_only_when_idle(self):
        self.make()
        self.make(); self.assertEqual(len(self.runs()), 1)                          # unchanged: reused
        self.job = True
        self.make(customer='Acme Bank'); self.assertEqual(len(self.runs()), 1)       # changed, but a job runs: kept
        self.job = False
        self.make(customer='Acme Bank'); self.assertEqual(len(self.runs()), 2)       # changed and idle: replaced
        self.assertEqual(sum(1 for c in self.ecs.calls if isinstance(c, tuple) and c[0] == 'stop_task'), 1)
        self.assertEqual(dw.container_status(dw.get_record('acme')), 'running')

    def test_stop_and_start(self):
        self.make()
        dw.stop('acme'); self.assertEqual(dw.container_status(dw.get_record('acme')), 'not-created')
        dw.start('acme'); self.assertEqual(len(self.runs()), 2)
        self.assertEqual(dw.container_status(dw.get_record('acme')), 'running')

    def test_a_task_answering_as_another_runtime_is_refused(self):
        self.http_runtime = 'someone-else'
        with self.assertRaises(RuntimeError) as cm: dw.create('acme', '', realm='eu')
        self.assertIn('10.10.1.41:8787 is answered by runtime', str(cm.exception))

    def test_no_running_task_has_no_address(self):
        with self.assertRaises(RuntimeError): dw.base_url(dw.record('ghost', '', 'eu'))


class Install(Base):
    def setUp(self):
        super().setUp()
        import workspace_web.app as wa
        self.wa = wa
        self.proxied = []

        def request(method, url, json=None, headers=None, timeout=None):
            self.proxied.append((method, url, dict(headers or {})))
            if url.endswith('/api/state'):
                return Resp({'config_exists': self.config_exists, 'job': {'running': False}})
            return Resp({'ok': True})
        self.p2 = [mock.patch.object(wa.requests, 'request', request), mock.patch.object(wa.subprocess, 'run', dw.subprocess.run)]
        for p in self.p2: p.start()
        self.http_runtime = 'acme'

    def tearDown(self):
        for p in self.p2: p.stop()
        super().tearDown()

    def install(self):
        job = {'workspace': 'acme', 'customer': '', 'realm': 'eu', 'log': [], 'done': False,
               'steps': [{'key': k, 'label': l, 'command': c, 'status': 'pending', 'detail': '', 'elapsed': None} for k, l, c in self.wa.install_steps()]}
        self.wa._run_install(job)
        return job

    def test_install_steps_follow_the_backend(self):
        self.assertEqual([k for k, _, _ in self.wa.install_steps()], ['cluster', 'runtime', 'taskdef', 'container', 'health', 'setup'])
        with mock.patch.dict(os.environ, {'INFOBLOX_DEMO_RUNTIME_BACKEND': 'docker'}):
            self.assertEqual(self.wa.install_steps(), self.wa.INSTALL_STEPS)

    def test_install_runs_without_docker(self):
        job = self.install()
        self.assertNotIn('error', job, job.get('error'))
        self.assertEqual({s['key']: s['status'] for s in job['steps']}, dict.fromkeys(['cluster', 'runtime', 'taskdef', 'container', 'health', 'setup'], 'ok'))
        self.assertIn('Registered', job['steps'][2]['detail']); self.assertIn('10.10.1.41:8787', job['steps'][3]['detail'])
        self.assertEqual(self.proxied[-1][1], 'http://10.10.1.41:8787/api/state')
        self.assertEqual(self.proxied[-1][2]['Host'], '127.0.0.1:8787')
        job = self.install()                                                            # again: everything reused
        self.assertIn('Current', job['steps'][2]['detail']); self.assertIn('Reusing the running task', job['steps'][3]['detail'])
        self.assertEqual(len(self.runs()), 1)

    def test_setup_fails_when_the_task_wrote_no_config(self):
        self.config_exists = False
        job = self.install()
        self.assertEqual(job['steps'][-1]['status'], 'failed'); self.assertIn('config.yaml was not created', job['error'])

    def test_no_container_instance_stops_the_install_early(self):
        self.ecs.instances = 0
        job = self.install()
        self.assertEqual(job['steps'][0]['status'], 'failed'); self.assertEqual(self.runs(), [])
        self.assertTrue(all(s['status'] == 'pending' for s in job['steps'][1:]))


if __name__ == '__main__':
    unittest.main()
