"""Workspaces as Amazon ECS tasks (ECS on EC2, awsvpc networking) instead of `docker run` on the controller.

Selected with INFOBLOX_DEMO_RUNTIME_BACKEND=ecs (default: docker). Each workspace is one task:

- its own task definition family (`<base family>-<workspace>`), copied from the administrator's base task definition
  (deploy/ecs/infoblox-demo-ecs.yaml) with this workspace's host directory bound at /workspace and the shared
  registry at /registry. The image, user, capabilities, roles and logging come from the base definition;
- its own network interface and private IP (awsvpc). The workspace API listens on that IP, port 8787, and the
  Workspace Manager calls it there. The DHCP relay (giaddr) becomes the task IP, so workspaces no longer share UDP 67;
- found by `startedBy` plus the tag Workspace=<name>, never by name alone.

Settings (environment of the Workspace Manager, e.g. /etc/infoblox-demo/portal.env):
  INFOBLOX_DEMO_ECS_CLUSTER, INFOBLOX_DEMO_ECS_TASK_DEFINITION (base family), INFOBLOX_DEMO_ECS_SUBNETS,
  INFOBLOX_DEMO_ECS_SECURITY_GROUPS (comma-separated), optional INFOBLOX_DEMO_ECS_CAPACITY_PROVIDER, INFOBLOX_DEMO_ECS_REGION.

Nothing here creates the cluster, roles or security groups: those come from the template, applied by an administrator.
The runtime token is passed as a RunTask override, so it is not stored in any task definition (callers with
ecs:DescribeTasks can still read it; keep that permission to administrators).
"""
from __future__ import annotations

import hashlib
import os
import re
import time

PORT = 8787
CONTAINER = 'workspace'
MANAGED_BY = 'infoblox-demo-workspace-manager'
STARTING = {'PROVISIONING', 'PENDING', 'ACTIVATING'}
SETTING_ENV = {
    'cluster': 'INFOBLOX_DEMO_ECS_CLUSTER',
    'task_definition': 'INFOBLOX_DEMO_ECS_TASK_DEFINITION',
    'subnets': 'INFOBLOX_DEMO_ECS_SUBNETS',
    'security_groups': 'INFOBLOX_DEMO_ECS_SECURITY_GROUPS',
}
# Started by setup when the workspace has no config.yaml yet, then the workspace API on the task IP.
COMMAND = ['sh', '-c', 'demo setup >/dev/null 2>&1 || true; exec demo web foreground --host 0.0.0.0 --port 8787']


def enabled():
    return os.environ.get('INFOBLOX_DEMO_RUNTIME_BACKEND', 'docker').strip().lower() == 'ecs'


def settings(env=None):
    env = os.environ if env is None else env
    split = lambda v: [x.strip() for x in (v or '').split(',') if x.strip()]
    return {'cluster': env.get(SETTING_ENV['cluster'], '').strip(),
            'task_definition': env.get(SETTING_ENV['task_definition'], '').strip(),
            'subnets': split(env.get(SETTING_ENV['subnets'])),
            'security_groups': split(env.get(SETTING_ENV['security_groups'])),
            'capacity_provider': env.get('INFOBLOX_DEMO_ECS_CAPACITY_PROVIDER', '').strip(),
            'region': env.get('INFOBLOX_DEMO_ECS_REGION', '').strip()}


def missing(cfg):
    return [SETTING_ENV[k] for k in SETTING_ENV if not cfg.get(k)]


def started_by(name):
    """ECS startedBy (36 characters at most): stable per workspace."""
    return 'ibdemo-' + hashlib.sha256(name.encode()).hexdigest()[:24]


def family(base, name):
    return f"{base}-{re.sub(r'[^A-Za-z0-9_-]', '-', name)}"[:255]


class EcsRuntime:
    def __init__(self, client=None, cfg=None, sleep=time.sleep, clock=time.time):
        self.cfg = cfg or settings()
        gone = missing(self.cfg)
        if gone:
            raise RuntimeError(f"ECS runtime not configured: set {', '.join(gone)} (see docs/ECS_MIGRATION_DESIGN.md)")
        if client is None:
            import boto3
            client = boto3.client('ecs', **({'region_name': self.cfg['region']} if self.cfg['region'] else {}))
        self.ecs, self.sleep, self.clock = client, sleep, clock

    # ------------------------------------------------------------------ cluster and task definition
    def check_cluster(self):
        got = self.ecs.describe_clusters(clusters=[self.cfg['cluster']]).get('clusters') or []
        c = next((x for x in got if x.get('status') == 'ACTIVE'), None)
        if not c:
            raise RuntimeError(f"ECS cluster {self.cfg['cluster']} not found or not active")
        if not c.get('registeredContainerInstancesCount'):
            raise RuntimeError(f"ECS cluster {c.get('clusterName')} has no container instance: register the controller (ECS agent)")
        return f"ECS cluster {c.get('clusterName')} · {c.get('registeredContainerInstancesCount')} instance(s) · {c.get('runningTasksCount', 0)} task(s)"

    def _base(self):
        return self.ecs.describe_task_definition(taskDefinition=self.cfg['task_definition'])['taskDefinition']

    def desired_definition(self, r, shared_dir, env):
        """Task definition for this workspace, from the base definition."""
        base = self._base()
        cons = [dict(c) for c in base.get('containerDefinitions') or []]
        main = next((c for c in cons if c.get('name') == CONTAINER), cons[0] if cons else None)
        if main is None:
            raise RuntimeError(f"Base task definition {self.cfg['task_definition']} has no container")
        keep = [e for e in main.get('environment') or [] if e.get('name') not in env]
        main.update(environment=sorted(keep + [{'name': k, 'value': str(v)} for k, v in env.items()], key=lambda e: e['name']),
                    command=COMMAND, mountPoints=[{'sourceVolume': 'workspace', 'containerPath': '/workspace'},
                                                  {'sourceVolume': 'registry', 'containerPath': '/registry'}],
                    portMappings=[{'containerPort': PORT, 'protocol': 'tcp'}])
        out = {'family': family(base['family'], r['workspace']), 'containerDefinitions': cons, 'networkMode': 'awsvpc',
               'requiresCompatibilities': base.get('requiresCompatibilities') or ['EC2'],
               'volumes': [{'name': 'workspace', 'host': {'sourcePath': str(r['path'])}},
                           {'name': 'registry', 'host': {'sourcePath': str(shared_dir)}}],
               'tags': [{'key': 'Workspace', 'value': r['workspace']}, {'key': 'ManagedBy', 'value': MANAGED_BY}]}
        for k in ('taskRoleArn', 'executionRoleArn', 'cpu', 'memory'):
            if base.get(k):
                out[k] = base[k]
        if base.get('networkMode') != 'awsvpc':
            raise RuntimeError(f"Base task definition {self.cfg['task_definition']} must use awsvpc networking")
        return out

    @staticmethod
    def _same(have, want):
        pick = lambda d: (d.get('containerDefinitions'), d.get('volumes'), d.get('taskRoleArn'), d.get('executionRoleArn'),
                          d.get('cpu'), d.get('memory'))
        return pick(have) == pick(want)

    def ensure_definition(self, r, shared_dir, env):
        """ARN of this workspace's task definition, registering a new revision only when it changed."""
        want = self.desired_definition(r, shared_dir, env)
        try:
            have = self.ecs.describe_task_definition(taskDefinition=want['family'])['taskDefinition']
        except Exception as e:   # botocore ClientError with code ClientException: no such family yet
            if (getattr(e, 'response', None) or {}).get('Error', {}).get('Code') != 'ClientException':
                raise
            have = None
        if have and self._same(have, want):
            return have['taskDefinitionArn'], False
        got = self.ecs.register_task_definition(**want)['taskDefinition']
        return got['taskDefinitionArn'], True

    # ------------------------------------------------------------------ tasks
    def find(self, r):
        """The workspace's live task (desired RUNNING), or None. Matched by startedBy and the Workspace tag."""
        arns = self.ecs.list_tasks(cluster=self.cfg['cluster'], startedBy=started_by(r['workspace']), desiredStatus='RUNNING').get('taskArns') or []
        if not arns:
            return None
        tasks = self.ecs.describe_tasks(cluster=self.cfg['cluster'], tasks=arns, include=['TAGS']).get('tasks') or []
        mine = [t for t in tasks if {x.get('key'): x.get('value') for x in t.get('tags') or []}.get('Workspace') == r['workspace']]
        return max(mine, key=lambda t: str(t.get('createdAt') or ''), default=None)

    def status(self, r):
        t = self.find(r)
        if not t:
            return 'not-created'
        s = t.get('lastStatus') or ''
        return 'running' if s == 'RUNNING' and self.address_of(t) else 'starting' if s in STARTING or s == 'RUNNING' else s.lower() or 'unknown'

    @staticmethod
    def address_of(t):
        for a in t.get('attachments') or []:
            for d in a.get('details') or []:
                if d.get('name') == 'privateIPv4Address' and d.get('value'):
                    return d['value']
        for c in t.get('containers') or []:
            for n in c.get('networkInterfaces') or []:
                if n.get('privateIpv4Address'):
                    return n['privateIpv4Address']
        return None

    def address(self, r):
        t = self.find(r)
        ip = self.address_of(t) if t else None
        if not ip:
            raise RuntimeError(f"Workspace {r['workspace']} has no running ECS task")
        return ip

    def drift(self, r, shared_dir, env):
        """Reasons the running task no longer matches its desired definition (empty = up to date)."""
        t = self.find(r)
        if not t:
            return []
        want = self.desired_definition(r, shared_dir, env)
        have = self.ecs.describe_task_definition(taskDefinition=t['taskDefinitionArn'])['taskDefinition']
        return [] if self._same(have, want) else ['task definition changed (image, settings or mounts)']

    def run(self, r, shared_dir, env, secret_env=None):
        arn, _ = self.ensure_definition(r, shared_dir, env)
        net = {'awsvpcConfiguration': {'subnets': self.cfg['subnets'], 'securityGroups': self.cfg['security_groups'], 'assignPublicIp': 'DISABLED'}}
        args = {'cluster': self.cfg['cluster'], 'taskDefinition': arn, 'count': 1, 'startedBy': started_by(r['workspace']),
                'networkConfiguration': net, 'enableECSManagedTags': True, 'propagateTags': 'TASK_DEFINITION',
                'tags': [{'key': 'Workspace', 'value': r['workspace']}, {'key': 'ManagedBy', 'value': MANAGED_BY}],
                'overrides': {'containerOverrides': [{'name': CONTAINER, 'environment': [{'name': k, 'value': str(v)} for k, v in (secret_env or {}).items()]}]}}
        if self.cfg['capacity_provider']:
            args['capacityProviderStrategy'] = [{'capacityProvider': self.cfg['capacity_provider'], 'weight': 1}]
        else:
            args['launchType'] = 'EC2'
        got = self.ecs.run_task(**args)
        if got.get('failures'):
            f = got['failures'][0]
            raise RuntimeError(f"ECS could not place the task: {f.get('reason')} {f.get('detail') or ''}".strip())
        return got['tasks'][0]['taskArn']

    def stop(self, r, reason='Stopped by the Workspace Manager'):
        t = self.find(r)
        if t:
            self.ecs.stop_task(cluster=self.cfg['cluster'], task=t['taskArn'], reason=reason[:255])
        return bool(t)

    def wait_running(self, r, timeout=240, interval=3):
        end = self.clock() + timeout
        while self.clock() < end:
            t = self.find(r)
            if t and t.get('lastStatus') == 'RUNNING' and self.address_of(t):
                return self.address_of(t)
            if t is None:
                stopped = self.ecs.list_tasks(cluster=self.cfg['cluster'], startedBy=started_by(r['workspace']), desiredStatus='STOPPED').get('taskArns') or []
                if stopped:
                    d = (self.ecs.describe_tasks(cluster=self.cfg['cluster'], tasks=stopped[:1]).get('tasks') or [{}])[0]
                    raise RuntimeError(f"ECS task stopped: {d.get('stoppedReason') or 'no reason given'}")
            self.sleep(interval)
        raise RuntimeError(f'ECS task for {r["workspace"]} did not reach RUNNING within {timeout}s')
