"""In-memory stand-in for the boto3 ECS client calls demo_ecs uses. No AWS calls."""
from __future__ import annotations

import copy
import itertools


class ClientError(Exception):
    def __init__(self, code, message):
        super().__init__(f"An error occurred ({code}): {message}")
        self.response = {'Error': {'Code': code, 'Message': message}}


BASE = {
    'family': 'infoblox-demo-workspace', 'revision': 1, 'networkMode': 'awsvpc', 'requiresCompatibilities': ['EC2'],
    'taskDefinitionArn': 'arn:aws:ecs:eu-north-1:111111111111:task-definition/infoblox-demo-workspace:1',
    'taskRoleArn': 'arn:aws:iam::111111111111:role/task', 'executionRoleArn': 'arn:aws:iam::111111111111:role/exec',
    'containerDefinitions': [{'name': 'workspace', 'image': '111111111111.dkr.ecr.eu-north-1.amazonaws.com/infoblox-nios-xaas-demo@sha256:aa',
                              'user': '1001:1001', 'environment': [{'name': 'HOME', 'value': '/workspace'}],
                              'linuxParameters': {'capabilities': {'drop': ['ALL'], 'add': ['NET_RAW', 'NET_BIND_SERVICE']}}}],
}


class FakeEcs:
    def __init__(self, instances=1, place=True):
        self.defs = {'infoblox-demo-workspace': [copy.deepcopy(BASE)]}
        self.tasks = []
        self.instances = instances
        self.place = place
        self.ids = itertools.count(1)
        self.calls = []
        self.ip_on_run = True

    # clusters
    def describe_clusters(self, clusters):
        self.calls.append('describe_clusters')
        return {'clusters': [{'clusterName': clusters[0], 'status': 'ACTIVE', 'registeredContainerInstancesCount': self.instances, 'runningTasksCount': len(self.tasks)}]}

    # task definitions
    def describe_task_definition(self, taskDefinition):
        fam = taskDefinition.split('/')[-1]
        name, _, rev = fam.partition(':')
        revs = self.defs.get(name)
        if not revs:
            raise ClientError('ClientException', 'Unable to describe task definition.')
        d = revs[int(rev) - 1] if rev else revs[-1]
        return {'taskDefinition': copy.deepcopy(d)}

    def register_task_definition(self, **kw):
        self.calls.append('register_task_definition')
        revs = self.defs.setdefault(kw['family'], [])
        d = copy.deepcopy(kw); d.pop('tags', None)
        d.update(revision=len(revs) + 1, taskDefinitionArn=f"arn:aws:ecs:eu-north-1:111111111111:task-definition/{kw['family']}:{len(revs) + 1}")
        revs.append(d)
        return {'taskDefinition': copy.deepcopy(d)}

    # tasks
    def run_task(self, **kw):
        self.calls.append(('run_task', kw))
        if not self.place:
            return {'tasks': [], 'failures': [{'reason': 'RESOURCE:ENI', 'detail': 'no free network interface'}]}
        n = next(self.ids)
        t = {'taskArn': f'arn:aws:ecs:eu-north-1:111111111111:task/infoblox-demo/{n}', 'taskDefinitionArn': kw['taskDefinition'],
             'startedBy': kw['startedBy'], 'lastStatus': 'RUNNING' if self.ip_on_run else 'PENDING', 'desiredStatus': 'RUNNING',
             'createdAt': f'2026-12-16T10:00:{n:02d}Z', 'tags': kw.get('tags', []), 'overrides': kw.get('overrides'),
             'attachments': [{'type': 'ElasticNetworkInterface', 'details': [{'name': 'privateIPv4Address', 'value': f'10.10.1.{40 + n}'}] if self.ip_on_run else []}]}
        self.tasks.append(t)
        return {'tasks': [copy.deepcopy(t)], 'failures': []}

    def list_tasks(self, cluster, startedBy, desiredStatus):
        return {'taskArns': [t['taskArn'] for t in self.tasks if t['startedBy'] == startedBy and t['desiredStatus'] == desiredStatus]}

    def describe_tasks(self, cluster, tasks, include=None):
        return {'tasks': [copy.deepcopy(t) for t in self.tasks if t['taskArn'] in tasks]}

    def stop_task(self, cluster, task, reason):
        self.calls.append(('stop_task', task))
        for t in self.tasks:
            if t['taskArn'] == task:
                t.update(desiredStatus='STOPPED', lastStatus='STOPPED', stoppedReason=reason)
