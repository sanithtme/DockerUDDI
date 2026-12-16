"""Workspaces as ECS tasks (demo_ecs) against a fake ECS API: per-workspace task definitions, matching by startedBy and
tag, awsvpc addresses, drift, placement failures and stopped tasks. No AWS calls."""
from __future__ import annotations

import json
import unittest

import demo_ecs
from fake_ecs import FakeEcs

CFG = {'cluster': 'infoblox-demo', 'task_definition': 'infoblox-demo-workspace', 'subnets': ['subnet-1'],
       'security_groups': ['sg-1'], 'capacity_provider': '', 'region': ''}
R = {'workspace': 'acme-bank-4f2a9c', 'path': '/var/lib/infoblox-nios-xaas-demo/users/acme-bank-4f2a9c'}
ENV = {'INFOBLOX_DEMO_RUNTIME_ID': 'acme-bank-4f2a9c', 'INFOBLOX_DEMO_REALM': 'eu'}
TOKEN = {'INFOBLOX_DEMO_RUNTIME_TOKEN': 'tok-not-real'}


class Settings(unittest.TestCase):
    def test_backend_switch_and_required_settings(self):
        self.assertFalse(demo_ecs.enabled() if 'INFOBLOX_DEMO_RUNTIME_BACKEND' not in __import__('os').environ else False)
        cfg = demo_ecs.settings({'INFOBLOX_DEMO_ECS_CLUSTER': 'c', 'INFOBLOX_DEMO_ECS_SUBNETS': 'subnet-a, subnet-b'})
        self.assertEqual(cfg['subnets'], ['subnet-a', 'subnet-b'])
        self.assertEqual(demo_ecs.missing(cfg), ['INFOBLOX_DEMO_ECS_TASK_DEFINITION', 'INFOBLOX_DEMO_ECS_SECURITY_GROUPS'])
        with self.assertRaises(RuntimeError) as cm:
            demo_ecs.EcsRuntime(client=FakeEcs(), cfg=cfg)
        self.assertIn('INFOBLOX_DEMO_ECS_TASK_DEFINITION', str(cm.exception))

    def test_started_by_and_family_are_valid_names(self):
        self.assertLessEqual(len(demo_ecs.started_by('x' * 48)), 36)
        self.assertNotEqual(demo_ecs.started_by('a'), demo_ecs.started_by('b'))
        self.assertEqual(demo_ecs.family('infoblox-demo-workspace', 'se.one_2'), 'infoblox-demo-workspace-se-one_2')


class Runtime(unittest.TestCase):
    def setUp(self):
        self.ecs = FakeEcs(); self.slept = []
        self.rt = demo_ecs.EcsRuntime(client=self.ecs, cfg=dict(CFG), sleep=self.slept.append, clock=lambda: len(self.slept) * 3.0)

    def test_cluster_check(self):
        self.assertIn('1 instance', self.rt.check_cluster())
        self.ecs.instances = 0
        with self.assertRaises(RuntimeError) as cm: self.rt.check_cluster()
        self.assertIn('no container instance', str(cm.exception))

    def test_task_definition_per_workspace_from_the_base(self):
        arn, changed = self.rt.ensure_definition(R, '/var/lib/infoblox-nios-xaas-demo-shared', ENV)
        self.assertTrue(changed); self.assertTrue(arn.endswith('infoblox-demo-workspace-acme-bank-4f2a9c:1'))
        d = self.ecs.defs['infoblox-demo-workspace-acme-bank-4f2a9c'][-1]
        c = d['containerDefinitions'][0]
        self.assertEqual(d['networkMode'], 'awsvpc')
        self.assertEqual(d['volumes'][0], {'name': 'workspace', 'host': {'sourcePath': R['path']}})
        self.assertEqual(c['user'], '1001:1001'); self.assertEqual(c['linuxParameters']['capabilities']['add'], ['NET_RAW', 'NET_BIND_SERVICE'])
        self.assertIn({'name': 'INFOBLOX_DEMO_REALM', 'value': 'eu'}, c['environment'])
        self.assertIn({'name': 'HOME', 'value': '/workspace'}, c['environment'])      # kept from the base
        self.assertNotIn('tok-not-real', json.dumps(d))                               # the token is never in a definition
        self.assertEqual(self.rt.ensure_definition(R, '/var/lib/infoblox-nios-xaas-demo-shared', ENV), (arn, False))
        arn2, changed = self.rt.ensure_definition(R, '/var/lib/infoblox-nios-xaas-demo-shared', {**ENV, 'INFOBLOX_DEMO_REALM': 'us'})
        self.assertTrue(changed); self.assertTrue(arn2.endswith(':2'))

    def test_run_find_address_stop(self):
        self.assertEqual(self.rt.status(R), 'not-created')
        arn = self.rt.run(R, '/shared', ENV, TOKEN)
        kw = next(c[1] for c in self.ecs.calls if isinstance(c, tuple) and c[0] == 'run_task')
        self.assertEqual(kw['networkConfiguration']['awsvpcConfiguration'], {'subnets': ['subnet-1'], 'securityGroups': ['sg-1'], 'assignPublicIp': 'DISABLED'})
        self.assertEqual(kw['launchType'], 'EC2')
        self.assertIn({'name': 'INFOBLOX_DEMO_RUNTIME_TOKEN', 'value': 'tok-not-real'}, kw['overrides']['containerOverrides'][0]['environment'])
        self.assertEqual(self.rt.status(R), 'running'); self.assertEqual(self.rt.address(R), '10.10.1.41')
        self.assertEqual(self.rt.wait_running(R), '10.10.1.41')
        self.assertEqual(self.rt.drift(R, '/shared', ENV), [])
        self.assertEqual(self.rt.drift(R, '/shared', {**ENV, 'INFOBLOX_DEMO_REALM': 'us'}), ['task definition changed (image, settings or mounts)'])
        self.assertTrue(self.rt.stop(R)); self.assertEqual(self.rt.status(R), 'not-created')
        self.assertFalse(self.rt.stop(R))
        self.assertTrue(arn.startswith('arn:aws:ecs'))

    def test_a_task_of_another_workspace_or_untagged_is_never_used(self):
        self.rt.run(R, '/shared', ENV, TOKEN)
        self.ecs.tasks[0]['tags'] = [{'key': 'Workspace', 'value': 'someone-else'}]
        self.assertEqual(self.rt.status(R), 'not-created')
        with self.assertRaises(RuntimeError): self.rt.address(R)

    def test_capacity_provider_and_placement_failure(self):
        self.rt.cfg['capacity_provider'] = 'controller-cp'
        self.rt.run(R, '/shared', ENV)
        kw = next(c[1] for c in self.ecs.calls if isinstance(c, tuple) and c[0] == 'run_task')
        self.assertNotIn('launchType', kw); self.assertEqual(kw['capacityProviderStrategy'][0]['capacityProvider'], 'controller-cp')
        self.ecs.place = False
        with self.assertRaises(RuntimeError) as cm: self.rt.run({**R, 'workspace': 'other'}, '/shared', ENV)
        self.assertIn('RESOURCE:ENI', str(cm.exception))

    def test_waiting_reports_a_stopped_task_and_times_out(self):
        self.ecs.ip_on_run = False
        self.rt.run(R, '/shared', ENV)
        self.assertEqual(self.rt.status(R), 'starting')
        with self.assertRaises(RuntimeError) as cm: self.rt.wait_running(R, timeout=9)
        self.assertIn('did not reach RUNNING', str(cm.exception))
        self.ecs.tasks[0].update(desiredStatus='STOPPED', lastStatus='STOPPED', stoppedReason='CannotPullContainerError')
        with self.assertRaises(RuntimeError) as cm: self.rt.wait_running(R, timeout=60)
        self.assertIn('CannotPullContainerError', str(cm.exception))

    def test_base_must_use_awsvpc(self):
        self.ecs.defs['infoblox-demo-workspace'][0]['networkMode'] = 'host'
        with self.assertRaises(RuntimeError) as cm: self.rt.ensure_definition(R, '/shared', ENV)
        self.assertIn('awsvpc', str(cm.exception))


if __name__ == '__main__':
    unittest.main()
