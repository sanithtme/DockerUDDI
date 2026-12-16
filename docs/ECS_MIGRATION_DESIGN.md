# Moving the workspaces from Docker on EC2 to Amazon ECS: design proposal

Status (2026-12-16): **code implemented and tested offline; nothing created in AWS.** ECS on EC2 (awsvpc) was chosen
(decision 1). The task role permissions (decision 2) are still open and are a template parameter. The Docker backend
stays the default. Creating the stack, changing IAM, or registering the controller with ECS needs approval. See
"Switching a controller to ECS" below.

## Today

One EC2 controller runs Docker. The Workspace Manager (`workspace_web`) runs `docker run` once per workspace
(`demo_workspace.docker_args`), with these settings:

- host networking;
- a bind-mounted `/workspace`;
- the controller's instance role through IMDS;
- a loopback port per workspace, which the Workspace Manager proxies to.

All workspaces share the host's IP, UDP 67, interfaces and AWS role. The Docker group is root-equivalent.

## Proposal

Run each workspace as one **ECS task** (one task definition, run per workspace) and the Workspace Manager as an
**ECS service**, both with `awsvpc` networking.

| Concern | Docker on EC2 now | ECS (awsvpc) |
|---|---|---|
| Start / stop a workspace | `docker run`, `docker start`, `docker rm` | `ecs:RunTask`, `StopTask`, `DescribeTasks` (tags: workspace, owner, realm) |
| Reaching the workspace API | `127.0.0.1:<port>`, unique ports allocated | The task's private IP on port 8787. Port allocation goes away. The runtime token stays |
| Network identity | Shared host IP | **Own ENI and IP per task.** The DHCP relay (giaddr) becomes the task IP, so the host-wide UDP 67 conflict and the DHCP lock are no longer needed |
| AWS credentials | Shared instance role via IMDS | **Task role per workspace family**, with IMDS blocked for tasks (`ECS_AWSVPC_BLOCK_IMDS`) |
| `/workspace` | Host directory | EFS access point per workspace (UID-scoped), or a host volume on ECS on EC2 with a single instance |
| SE access to the Docker socket | Needed today (group membership) | None. Only the Workspace Manager's task role may call RunTask |
| Image | Built on the controller | Pushed to ECR, pinned by digest |

## Decision 1: Fargate or ECS on EC2

| | Fargate | ECS on EC2 (controller becomes the container instance) |
|---|---|---|
| Hosts to patch | None | One (the controller, as now) |
| Spoofed-source DNS (`dns_source_mode: spoof`) | **Not possible.** The source/destination check cannot be disabled on Fargate ENIs. EDNS mode, the current default, still works | Possible only if the task ENI's source/destination check can be turned off. ECS manages these ENIs, so **this must be tested** |
| `dras` (needs `cap_net_bind_service,cap_net_raw` as file caps) | Fargate accepts only `SYS_PTRACE` in `capabilities.add`, so the default capability set decides. **Must be tested** before choosing | Same capability model as today (`NET_RAW` and `NET_BIND_SERVICE` in the bounding set) |
| Cost of a workspace left running 10 days | Per-task vCPU and memory, billed even when idle | Shares the existing instance |
| Persistence | EFS required | Host volume (one instance) or EFS |

**Recommendation: ECS on EC2 first.**

- It keeps the DHCP and raw-socket behaviour that was verified live on 2026-12-14.
- It removes the Docker socket, shared ports and shared IMDS credentials, which were the main isolation gaps.
- It allows a later move to Fargate once EDNS-only DNS is accepted and the `dras` capabilities are confirmed there.

### Why not EKS

EKS would give the same per-pod networking and IAM, but:

- it adds a Kubernetes control plane, billed per cluster-hour;
- it needs cluster upgrades and add-ons (VPC CNI, load balancer controller, IRSA or Pod Identity);
- it needs Kubernetes skills to operate.

The demo needs none of what EKS adds over ECS (scheduling across many nodes, Helm, an operator ecosystem). Raw sockets,
`NET_RAW` and the source/destination check raise the same questions there. EKS is only worth it if the Demo Center
has to join an existing Kubernetes platform.

## Decision 2: what each task may do in AWS

**Option A: the task role keeps today's controller permissions.** This is simpler, but every workspace can still
touch every demo VPN.

**Option B: tag-scoped permissions (recommended).**

- The task role may delete or modify only resources tagged with its own workspace (`aws:ResourceTag/Runtime`).
- Creating requires that tag (`aws:RequestTag`).
- Shared VPC, subnet, route table and VGW actions stay read-only.

## What is implemented

Selected with `INFOBLOX_DEMO_RUNTIME_BACKEND=ecs` in `/etc/infoblox-demo/portal.env`. Without it, nothing changes.

- **`backend/src/demo_ecs.py`.** Each workspace is one ECS task:
  - its own task definition family `infoblox-demo-workspace-<workspace>`, copied from the base definition in the
    template, with the workspace directory at `/workspace` and the shared registry at `/registry` (host volumes);
  - a new revision is registered only when the settings changed;
  - found by `startedBy` (a hash of the name) plus the tag `Workspace=<name>`, never by name alone;
  - awsvpc networking with no public IP. The workspace API listens on the task IP, port 8787;
  - the runtime token goes in a RunTask override, not in the task definition.
- **`demo_workspace`.**
  - `create`, `start`, `stop` and `container_status` dispatch to ECS.
  - `base_url(r)` returns the task IP instead of `127.0.0.1:<port>`.
  - Portal calls send `Host: 127.0.0.1:8787`, so the container keeps its loopback Host check; the runtime token
    authenticates.
  - A task whose definition drifted is replaced only when no job runs, as with Docker.
- **`workspace_web`.**
  - The install steps are cluster, directory, task definition, task, health, and `config.yaml`. The task runs
    `demo setup` itself before starting the API.
  - There is no `docker build`: the image comes from ECR through the base task definition.
  - The proxy calls the task IP.
- **`deploy/ecs/infoblox-demo-ecs.yaml`.** CloudFormation template for the ECR repository, cluster, base task
  definition, roles, task security group, log group and the Workspace Manager policy. It does not touch the shared
  VPC, subnet, route table or VGW.
- **Tests.**
  - `tests/fake_ecs.py` fakes the ECS API.
  - `tests/test_ecs_runtime.py` covers task definitions, matching, drift, placement failures and stopped tasks.
  - `tests/test_ecs_workspaces.py` covers create/start/stop, the install job and the proxy with no Docker call.

Not implemented: the expiry report as a scheduled ECS task (it stays a systemd timer on the controller), EFS or
DynamoDB for the registry, and `ecs:ExecuteCommand`.

## Switching a controller to ECS

Every command for a full end-to-end test (set-up, smoke test, Demo Center run, rollback) is in
[ECS_E2E_RUNBOOK.md](ECS_E2E_RUNBOOK.md). The steps below are the summary.

Each step marked **(approval)** changes the AWS account or the controller; do it only after approval.

1. **Check how many tasks fit (read-only).** With awsvpc every task uses one network interface (ENI). The controller's
   own ENI counts too. A t3.medium, for example, has 3 ENIs, which leaves 2 workspaces. ENI trunking raises this, but
   only on supported instance types. Check the instance type and the AWS limits for it before going further.
2. **Create the stack (approval).** Use `deploy/ecs/infoblox-demo-ecs.yaml` with the VPC, the controller security
   group, `WorkspaceUser` = the uid:gid of the portal account (`id -u infoblox-demo`), and the task role policies
   (decision 2).
3. **Push the image (approval).** Log in to ECR, then build, tag and push the image to the `RepositoryUri` output.
   Pin it by digest in `ImageUri`, then update the stack.
4. **Attach `WorkspaceManagerPolicyArn` to the controller instance role (approval, IAM change).**
5. **Register the controller as a container instance (approval).** Install the agent (`sudo dnf install -y ecs-init`).
   Write `/etc/ecs/ecs.config`:

   ```text
   ECS_CLUSTER=infoblox-demo
   ECS_ENABLE_TASK_IAM_ROLE=true
   ECS_AWSVPC_BLOCK_IMDS=true
   ```

   Then run `sudo systemctl enable --now ecs`. Docker keeps running; ECS uses the same daemon.
6. **Configure the portal.** Add the `PortalEnv` output lines to `/etc/infoblox-demo/portal.env`, with the shared
   client subnet ID, and restart the Workspace Manager.
7. **Move a workspace (no cloud resources deleted).** Stop its container (`docker stop infoblox-demo-<name>`), then
   run `demo-workspace start <name>`. The task uses the same workspace directory, so its config, deployment record
   and PSKs are kept. Going back means stopping the task and starting the container.

### What changes for a workspace on ECS

- **AWS identity:** the task role, not the controller instance role. Tasks cannot reach IMDS.
- **DHCP relay (giaddr):** the task's own IP. Workspaces no longer share UDP 67 on the host.
  `unified_demo.dhcp_scope` derives the scope from the relay as before.
- **DNS spoof mode:** depends on the source/destination check of the task ENI. `edns` (the default) is unaffected.
- **Internet access:** awsvpc tasks on the EC2 launch type get no public IP. If the shared subnet reaches the
  internet through an internet gateway, tasks there cannot reach the Infoblox Portal or the AWS APIs. They need a task
  subnet whose default route is a NAT gateway (runbook step 2), in the controller's Availability Zone.
- **Constraint:** host volumes tie every task to the controller. Run one container instance only, until the registry
  and workspaces move to EFS or DynamoDB.

Not validated live: task placement, ENI limits, task role permissions, DHCP and DNS from a task IP, and the agent
settings on this controller.

## AWS resources to create (each one needs your approval)

- ECR repository.
- ECS cluster:
  - capacity provider, or registration of the existing controller;
  - container agent settings, including blocking IMDS for tasks.
- Task definitions for the workspace and the Workspace Manager.
- Task execution role, workspace task role (Option A or B) and Workspace Manager task role (`ecs:RunTask` on the
  workspace task definition only, plus `iam:PassRole` for that role).
- Security groups:
  - Workspace Manager to tasks on TCP 8787;
  - tasks to and from the NIOS-XaaS service networks on UDP 53 and UDP 67;
  - SSM port forwarding to the Workspace Manager only.
- EFS file system and access points, if used.
- CloudWatch log group.

## Not changed

- Region, shared VPC, subnet, route table, VGW, ASNs and ownership tags.
- CSP calls, deployment phases, READY verification.
- Cleanup stays disabled.
- Existing Docker workspaces keep running. Migrating one means stopping its container and starting its task on the
  same workspace files. No cloud resources are deleted.
