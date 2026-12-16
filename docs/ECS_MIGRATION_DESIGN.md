# Moving the workspaces from Docker on EC2 to Amazon ECS: design proposal

Status: **proposal, nothing implemented or created in AWS.** It needs two decisions (below) and approval before any
ECS cluster, ECR repository, IAM role, EFS file system or security group is created in the account.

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

## Code changes (after the decisions)

1. **Launcher abstraction.** In `demo_workspace`, add a `backend` setting (`docker` | `ecs`). The ECS backend:
   - implements `start`, `status`, `stop` and `address` with boto3 `ecs` calls;
   - finds tasks by the tags `Workspace` and `Runtime`, never by name alone.

   `workspace_web` proxies to `address(r)` instead of `127.0.0.1:port`.
2. **Installer steps** in `workspace_web._run_install` become "task definition present, task running, health, `demo
   setup`". `demo setup` then runs from the task's entrypoint, or through `ecs:ExecuteCommand`.
3. **DHCP.** The relay comes from the task's own IP. `unified_demo.dhcp_scope` already derives the scope from the
   relay. The `/registry` DHCP lock becomes optional.
4. **Allocator registry** (SQLite on `/registry`): move it to EFS, or to DynamoDB conditional writes if there will be
   more than one container instance.
5. **Expiry report.** Run the scan as a scheduled ECS task (EventBridge Scheduler) over EFS, instead of the systemd
   timer.
6. **Tests.** Add a fake ECS client (RunTask, DescribeTasks, StopTask) and keep the Docker backend tests.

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
