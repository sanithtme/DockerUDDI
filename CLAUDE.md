# Infoblox NIOS-XaaS Demo — Claude Code project context

Author: Sanith V Kumar, TME. Context snapshot: 2026-12-04. Source baseline: Backend MVP v1.2.0 archive, plus recorded live tests from November 2026. Git repository: `https://github.com/sanithtme/DockerUDDI.git`; last observed deployed source commit `542a7db`. This is a handover, not a claim that the current Git HEAD or cloud state has been checked. Inspect the actual checkout before editing. Never assume release notes prove implementation.

## 1. Mission and scope

Provide an internal self-service demo automation backend for Sales Engineers (SEs). An SE should be able to create an independent demo runtime, supply their Infoblox tenant credential, provision NIOS-XaaS DNS/DHCP/Threat Defense and AWS connectivity, generate demonstrable traffic, recover from interruption, and clean up without manually constructing cloud infrastructure. Reuse one controller and shared AWS network to reduce cost. Support multiple SEs and multiple demos in the same tenant without adopting or overwriting unrelated resources. Backend CLI first; frontend/portal is deferred until the backend works reliably. Historical GUI files or references may remain in Git; do not make them a dependency of the MVP.

## 2. Actual environment and access

- AWS account used in testing: `905418046272` (AWS-Discovery-PM-Dev). Region `eu-north-1` (Stockholm).
- Controller EC2: `i-04f257994dfb8bbd5`, observed private IP `10.10.1.123`, Amazon Linux 2023, Docker Engine 25.0.14 observed. Python 3.11 in the image. Actual instance type, RAM, disk and deployed IAM policy are not established here.
- SE workstation: Windows PowerShell, AWS CLI v2, Session Manager plugin, AWS Identity Center profile `infoblox-sales`. Git authoring checkout was under `C:\Users\svasanthakumar\OneDrive - Infoblox Inc\UDDI\dockeruddi`; Linux checkout `/home/ssm-user/uddi-xaas/DockerUDDI` (verify with `pwd`/`git rev-parse --show-toplevel`).
- Access uses AWS SSO and SSM Session Manager, not inbound SSH. Current shell identity is `ssm-user`, UID/GID 1001 in testing, for every SE. SSM control plane exposes the initiating SSO ARN through DescribeSessions, but this does not bind a particular shell/HTTP request to a verified human automatically. STS inside the controller/container normally identifies the EC2 instance role, not the human.
- Infoblox API base `https://csp.infoblox.com`, Authorization scheme `Token`, NIOS-XaaS service location `AWS Europe (Frankfurt)`. AWS region and Infoblox location are deliberately distinct.
- Treat identifiers above as historical lab references, not hardcoded application defaults or authorization. Do not include real credentials in code, documentation, commits, logs or prompts. Previously pasted keys must be rotated.

```mermaid
flowchart TD
  A[SE workstation / AWS SSO] --> B[SSM Session Manager]
  B --> C[Shared EC2 controller / ssm-user]
  C --> D[install-demo.sh]
  D --> E[Container A / workspace A]
  D --> F[Container B / workspace B]
  E --> G[Python orchestration / AWS SDK + Infoblox REST]
  F --> G
  G --> H[Shared VPC / subnet / route table / VGW]
  G --> I[Per-deployment NIOS-XaaS service and access location]
  H --> J[Per-deployment CGWs and VPNs]
  J <-->|IPsec and BGP| I
  H --> K[Dedicated demo client EC2]
  E --> L[DNS / TD / DHCP traffic via host network]
  F --> L
  L --> I
```

## 3. Repository and execution map

| Path | Role |
|---|---|
| `install-demo.sh` | Host runtime creation, directory bootstrap, Docker image and preflight |
| `Dockerfile` | Python 3.11 slim, iproute2/dnsutils/CA certificates, copies source, installs dependencies, creates source-based demo wrapper, sleep infinity |
| `pyproject.toml` | Package metadata 1.2.0, Python >=3.10, dependencies and dev extras |
| `backend/src/demo_launcher.py` | CLI entry, workspace setup, dispatch to unified orchestration or telemetry CLI |
| `backend/src/demo_identity.py` | Workspace path, owner label, permission checks and numeric UID fallback |
| `backend/unified_demo.py` | Invokes deployment engine in workspace/deployment; derives telemetry config from ready state |
| `backend/deployment/demo_tool.py` | CSP, Platform, AWS, Progress classes; doctor/deploy/status/cleanup, selection and locks |
| `backend/src/demo_cli/main.py` | Granular DNS, DHCP, IPAM, zones, asset, TD and traffic commands |
| `backend/src/asset_discovery/`, `asset_store/` | Asset Insights fetch, normalize and persist |
| `backend/src/ddi_zones/` | DNS zone/record and IPAM provisioning |
| `backend/src/generators/` | DNS/DHCP wire operations, threat domains, TIDE and TD scenarios |
| `backend/src/orchestrator/`, `demo_core/`, `providers/`, `verification/` | Workflow, safety, config, ledger, provider abstractions and verification |
| `config/unified.example.yaml` | Default infrastructure + telemetry configuration copied by setup |
| `config/config.example.yaml` | Standalone traffic configuration |
| `docs/iam/` | Example IAM policies, not proof of deployed permissions |
| `tests/` | Mock/fake API, DHCP server and traffic tests; inspect coverage before claiming deployment tests |
| `docs/`, `RELEASE_NOTES*` | Historical design and usage; source and observed tests take precedence |

CLI dispatch: `/usr/local/bin/demo` wrapper imports `demo_launcher` using `PYTHONPATH=/app/backend/src`; launcher maps `readiness` to `doctor` and invokes `backend/unified_demo.py`, which invokes `demo_tool.py` in `/workspace/deployment`. Other commands use `demo_cli.main` with generated telemetry config when available. Dockerfile uses direct source imports to avoid previous wheel packaging failure (`ModuleNotFoundError: demo_launcher`). Do not reintroduce that failure. The current pyproject package discovery may not include top-level modules in a regular wheel; validate both wheel and editable installs if changing packaging.

## 4. Docker runtime and isolation

One common image `infoblox-nios-xaas-demo-backend-mvp:1.2.0` (287 MB observed) is built once per version; each installer invocation creates a separate container and host directory. Example successful runtime `sanith-20261125-143344`, container `infoblox-demo-sanith-20261125-143344`. Name is sanitized and appended with UTC timestamp to seconds; same-second collisions are possible and need a random suffix/atomic creation. Customer is a label. No manual Linux account provisioning is required in this MVP.

Host directory default `/var/lib/infoblox-nios-xaas-demo-mvp/users/<runtime>` (root override `INFOBLOX_DEMO_RUNTIME_ROOT`), mounted at `/workspace`. Installer bootstraps parent using sudo if absent, sets 0700, checks Docker, builds image if tag missing, launches container, checks write access, `demo --help`, `demo setup`, then status (status failure is only a note). Failed preflight removes container but does not guarantee directory removal. It does not provision cloud resources.

Actual launch flags:

```bash
docker run -d --name "$CONTAINER" --restart unless-stopped --network host \
  --user "$(id -u):$(id -g)" -e HOME=/workspace \
  --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE \
  -e PYTHONUNBUFFERED=1 -e INFOBLOX_DEMO_OWNER="$SAFE_SE" \
  -e INFOBLOX_DEMO_CUSTOMER="$CUSTOMER" -e INFOBLOX_DEMO_RUNTIME_ID="$RUNTIME" \
  -e INFOBLOX_DEMO_WORKSPACE=/workspace -v "$WORKSPACE:/workspace" "$IMAGE"
```

- Separate PID/mount namespaces, writable image layers, bind directories, configuration and shell environments. Shared kernel, host UID/GID, CPU/RAM, host network, AWS instance role. No verified CPU/RAM limits, user namespaces or network isolation.
- `INFOBLOX_DEMO_OWNER` is a self-declared label, not verified identity. `demo_identity.identity()` prefers it, then LOGNAME/USER, passwd/getpass, numeric UID fallback. Shell prompt `I have no name!` is expected for UID 1001 absent from image passwd. Production flag checking only the label is not a security boundary.
- `--network host` was chosen to simplify DHCP relay and raw packet traffic. All containers share ports, interfaces, routing and IMDS access. NET_RAW requested but effective non-root capability and UDP 67 binding must be tested. Do not grant unrestricted privileged mode.
- Docker group is root-equivalent; shared `ssm-user` can access all directories/containers. 0700 does not separate users sharing the same UID. This is operational isolation for trusted test users, NOT hostile multi-tenant isolation. Stronger production design: authenticated SSO identity, restricted service broker or separate EC2/UIDs, scoped AWS roles, no direct Docker socket access, isolated network namespaces and narrowly controlled DHCP helper. Do not claim Docker alone protects secrets from other host users.
- Exported API key is per shell/child process even without Docker. It is not automatically inherited by a second docker exec shell. Avoid shell history; do not persist keys. Surviving processes can retain credentials. Host privileged users can inspect process memory/environment.

## 5. AWS and NIOS-XaaS network design

| Setting | Default / observed |
|---|---|
| Shared VPC | name `Infoblox-Sales-Demo`, `10.10.0.0/16`; observed `vpc-0265df3861d3a1599` |
| Shared client subnet | `10.10.1.0/24`; observed `subnet-0482cd0406fa0ca59` |
| Route table | observed `rtb-01c933d94f651a955` |
| VGW | observed `vgw-0b387780fdb301232`, ASN 64512 |
| Customer gateway ASN / NIOS-X local ASN | 65500, not randomized |
| Service pool | `10.20.0.0/16` split into /24; service IP third usable host (.3), neighbours .4/.5 |
| Tunnel pool | `169.254.<21..254>.0/30`, two selected /30 per demo; AWS creates two tunnels per VPN, only one selected per VPN in current design |
| Demo client | `t3.micro`, AL2023 AMI via SSM public parameter, `Infoblox-Demo-Client-Profile`; user data installs bind-utils/jq and `ibdig` targeting service IP |
| Endpoint | size S, dynamic routing, AWS preferred provider, keepalive 30s, hold 90s |
| Provisioning | timeout 900s, CSP poll 20s; AWS BGP poll 15s |

Shared resources: controller, VPC, subnet, route table, VGW (and IGW where used). Per deployment: service network, universal service, endpoint, access location, credentials/PSKs, two CGWs, two VPN connections, client EC2/security group and state. VPC routing propagates BGP routes via shared VGW; not a per-container routing table. Actual NIOS-X advertised service routes may be /32, not the entire allocated /24. AWS client subnet is distinct from service network and DHCP scope.

```mermaid
flowchart LR
  A[Controller / traffic or demo client] --> B[Shared subnet route table]
  B --> C[VGW ASN 64512]
  C --> D[VPN 1 / CGW 1]
  C --> E[VPN 2 / CGW 2]
  D <-->|IPsec / BGP| F[Primary NIOS-X node ASN 65500]
  E <-->|IPsec / BGP| G[Secondary NIOS-X node ASN 65500]
  F --> H[Service IP DNS DHCP TD]
  G --> H
```

Allocation: `Platform.used_service_networks()` checks tagged CGWs/instances and local active states; `used_tunnel_cidrs()` checks AWS VPN options and local state. Existing saved allocations are returned without revalidation. No global atomic reservation, no CSP inventory check for service network, no pagination guarantee. The configured service pool has 256 theoretical /24s and the tunnel candidate list 234 /30s (117 pairs theoretical), before conflicts/reserved ranges/AWS quotas. Actual capacity is lower and not validated. Concurrent dry-runs in separate containers can choose identical addresses. Use shared transactional registry (SQLite on one host or DynamoDB conditional writes across hosts), inventory reconciliation, reservation leases and explicit release only after verified cleanup. Do not use random ASN as a substitute for address uniqueness.

## 6. Infoblox API integration and deployment lifecycle

Source-observed API paths (not a guarantee of current API contract): `/api/universalinfra/v1/endpoints/`, `/api/universalinfra/v1/accesslocations`, `/api/universalinfra/v1/consolidated/configure`, `/api/atcfw/v1/security_policies?_fields=id,name,is_default`. Validate schema/pagination against approved API documentation and actual sanitized responses. No invented API paths. Current endpoint name `Infoblox-Sales-<deployment-id>-Endpoint`, site `...-SITE`, managed tag `Infoblox-Sales-Demo`. Preserve legacy naming/tag recognition; branding changes must not break ownership.

Current sequence:
1. `doctor`: validates required config sections, STS identity, shared network dry discovery, TD policy lookup if enabled. Prints DNS/DHCP/TD config booleans; this is NOT comprehensive license/entitlement validation or IAM/quota verification.
2. `deploy`: calls shared infrastructure discovery/creation before selecting/locking deployment (unsafe ordering to fix). Generates `demo-<UTC timestamp>-<random hex>` or selects saved plan/state.
3. Allocate service and tunnel networks, load/generate two PSKs (or supplied IPSEC_PSK). Dry run saves `.pending-plan.json` locally; no intended remote mutations.
4. CSP consolidated CREATE initially requests DNS, endpoint, access location, credentials and BGP peers; initial access IP placeholders `1.1.1.1`/`1.2.3.4` are replaced later. Poll for two POP addresses. Never send demo traffic to placeholders.
5. Create/reuse VGW, CGWs (POP public IPs), dynamic VPNs with selected inside CIDRs and PSKs. Obtain AWS outside addresses. Enable route propagation; create/reuse dedicated client EC2.
6. CSP consolidated UPDATE sets actual outside IPs, `cloud_cidr`, DNS/DHCP/DFP capabilities and security policy. Current code selects first access location/tunnels; verify exact IDs and primary/secondary mapping before any update. Policy lookup can fall back to default/first policy; do not silently choose unintended policy in production.
7. Poll AWS telemetry until selected tunnels report UP and accepted route count >=1. Current code takes first telemetry entry rather than matching outside IP; fix this. On timeout preserve state as `bgp-attention`; currently returns normally (exit 0), causing misleading telemetry generation warning. No readiness until actual connectivity/expected routes verified.
8. On ready, remove pending plan, generate `telemetry.config.yaml` from ready deployment, then run traffic on request.

## 7. Persistent state, status and recovery

```text
/workspace/
  config.yaml                  # 0600, copied from unified example
  telemetry.config.yaml        # generated after ready deployment
  deployment/
    .pending-plan.json         # saved dry-run plan
    deployment-state/<id>.json # checkpoint, mode 0600
    deployment-state/<id>.lock # fcntl flock + PID
    .demo-secrets/<id>.json    # PSKs, mode 0600
  state/                       # assets, domains, DHCP client/lease state
  reports/
  logs/
```

Checkpoint phases: planned -> csp-ready -> aws-vpn-ready -> client-ready -> csp-tunnels-updated -> ready OR bgp-attention; cleaned is terminal intent. State stores deployment ID, network, region, VPC/subnet/route table IDs, service IP, POP IPs, CGW/VPN IDs, outside IPs, client ID and final telemetry. Current code does not reliably persist exact CSP IDs or each individual resource immediately after creation. Writes are non-atomic. Corrupt JSON is silently skipped. Locks are local per deployment, not global/runtime-wide; cleanup does not use the same lock. Lock file is opened with `w` before flock, which can truncate PID. Fix with atomic state writes, explicit state schema and error handling, per-runtime lifecycle lock and per-resource checkpoints.

Progress uses a thread with TTY spinner and periodic non-TTY output (10s); PYTHONUNBUFFERED=1. Status uses saved phase and lock state, not live cloud health. BGP telemetry is saved at completion/timeout, not every poll. `bgp-attention` falls outside phase order and earlier ticks can be wrong. Required semantics: ✓ confirmed, ⠋ running, ○ pending, ⚠ attention, ✗ failed. Persist last updated/phase start/heartbeat and telemetry during polling. Do not show false readiness or successful cleanup. Distinguish checkpoint status from live observations.

## 8. CLI operating guide

On Windows (authorized profile):

```powershell
aws sso login --profile infoblox-sales
aws sts get-caller-identity --profile infoblox-sales
aws ssm start-session --target i-04f257994dfb8bbd5 --region eu-north-1 --profile infoblox-sales
```

On Linux host, administrator installs Docker once (`sudo dnf install -y docker`, `sudo systemctl enable --now docker`), configures approved daemon access. Do not grant general SE Docker/sudo access in production. Verify `docker info`. From actual repo root:

```bash
git status
git pull --ff-only
grep -n 'IMAGE=' install-demo.sh
docker build -t infoblox-nios-xaas-demo-backend-mvp:1.2.0 .
bash install-demo.sh
```

Image is only built by installer if missing; Git pull does not refresh existing image. Use new version/tag or explicit rebuild and recreate runtime safely; preserve existing workspace and do not delete remote resources implicitly. Run installer once per new demo, not per command. Enter exact printed container name:

```bash
docker exec -it infoblox-demo-sanith-20261125-143344 bash
read -rsp 'Infoblox API key: ' INFOBLOX_API_KEY; echo
export INFOBLOX_API_KEY
demo readiness
demo status
demo deploy --dry-run --new
```

**Known blocker:** do not assume the next real deploy works in v1.2.0. Intended contract is `demo deploy` executes saved new plan or resumes the active deployment, while `demo deploy --new` creates a fresh ID. Actual saved-plan execution can select unrelated endpoint and block; running --new again can leave stale pending plan. Fix before multi-user rollout. Explicit `demo status --deployment-id <id>` is available; explicit `demo deploy --deployment-id <id>` exists but is not a safe bypass of CSP discovery bug. Do not delete unrelated endpoints to get past it.

After backend fixes and verified ready state: `demo traffic --deployment-id <id>`, `demo traffic --dry-run --deployment-id <id>`, `demo traffic --skip-dhcp --deployment-id <id>`. `demo cleanup --deployment-id <id>` exists but current implementation is incomplete and unsafe to treat as full cleanup; see section 11. Use `unset INFOBLOX_API_KEY` when finished. Host `demo` may not exist; CLI runs inside container. Second shell can inspect status but needs its own credential for API operations.

## 9. Traffic and telemetry

`backend/unified_demo.py` selects exactly one ready state (or explicit ID), generates target DNS server from service IP and uses same IP for DHCP unless overridden. Asset Insights supplies inventory for DNS/TD, TIDE supplies threat domains, DNS zone tests create configured internal records, and IPAM manages DHCP scope. Default DNS source mode spoof, query type A, max assets 500, TIDE limit 100, safety max 200 QPS, max duration 900s, public DNS target disabled. Only authorized lab targets. Never use public resolver or arbitrary customer network for synthetic traffic.

Default DHCP config: `10.40.0.0/24`, range `.100-.200`, IP space `unified-sales-demo`, relay address configured or inferred from local route. These are shared defaults, NOT automatically deployment-unique. DHCP server selects subnet based on giaddr; relay IP must be owned/reachable and valid for the scope. Verify UDP 67 both directions, port availability, effective capabilities, security groups and return routing. Host networking can cause concurrent UDP 67 conflicts. Separate DHCP services do not eliminate shared local port conflict. Native relay uses unicast to DHCP service; synthetic clients use generated MAC/hostname independent of Asset Insights. Current default MAC prefix `02:dd:10` + index is not deployment namespaced. Implement per-deployment namespace, scoped IPAM objects, validated DHCP host resolution and concurrent relay handling. Do not claim DHCP isolation tested in containers.

Granular CLI (inspect `--help` for options):

```bash
demo prepare
demo ipam hosts
demo ipam apply --dry-run
demo ipam status
demo dhcp synthetic --count 10 --dry-run
demo dhcp synthetic --count 10
demo zones hosts
demo zones status
demo dns run --all
```

Prefer generated config from ready state; granular commands may bypass unified ready gate, so harden them before general use. Historical DHCP docs describe asset-based DHCP too; synthetic path is distinct. Native DORA = DISCOVER/OFFER/REQUEST/ACK. No claim of full live end-to-end success in v1.2.0.

## 10. IAM, credentials and supply-chain security

Example files `docs/iam/controller-role-policy.example.json`, `demo-client-role-policy.example.json`, `se-ssm-policy.example.json`. Controller example allows EC2 Describe VPC/subnet/routes/IGW/VGW/CGW/VPN/instances/SG; create/modify VPC/subnet/IGW/routes; attach VGW, create/delete CGW/VPN, route propagation, create/delete SG, tags, run/terminate instances; SSM GetParameter for AL2023 AMI; STS GetCallerIdentity; iam:PassRole restricted to approved client role and ec2.amazonaws.com. Many EC2 actions use Resource `*`. Demo client example has empty statements. SE example limits StartSession to controller and shell document, own session resume/terminate, discovery. Verify real IAM, SSM managed instance permissions and session ARN patterns; do not assume example policies deployed or complete. Current test SSO role was AWSAdministratorAccess, not least privilege.

Controller role credentials via IMDS are shared by host-network containers. Application tags are not IAM enforcement. Use trusted broker/scoped roles and block arbitrary IMDS access in production. API key is Infoblox authorization, not SE identity. PSKs persist for reconciliation; never regenerate when existing remote tunnel requires original. Avoid leaking API response bodies that may contain secrets. Redact diagnostics. Add `.dockerignore` to exclude .git, .venv, state, secrets, backups and local config before building (baseline lacks one; COPY . /app can embed sensitive files). Pin dependencies and base image, scan images, review internal/vendor code.

Dependencies: scapy>=2.5,<3, PyYAML>=6.0, boto3>=1.34, requests>=2.31; dev pytest>=7, ruff>=0.4. Dockerfile duplicates dependency declarations; no requirements.txt in baseline. Use clean venv and `python -m pip install -e .`, `python -m pip install pip-audit`, `python -m pip_audit --desc` or `--format json --output pip-audit-report.json`. pip-audit observed skips: asset-insights-ddi-demo 0.2.0, infoblox-unified-sales-demo 1.2.0, iqtd 1.9.0 (not found on PyPI). These are not audited, not proof of no vulnerabilities. Audit transitive dependencies, review internal source, scan OS packages with Trivy/Grype, secrets with Gitleaks, SAST with Bandit/Semgrep. Add generated dependency lock/requirements and CI only after verifying reproducibility.

## 11. Cleanup and 10-day expiry — not implemented fully

Actual `cleanup()` selects local active state, deletes recorded VPNs, waits 10s, deletes CGWs, terminates client, deletes SGs by DeploymentId, catches and ignores ClientError, marks cleaned and removes PSKs. It does NOT delete CSP universal service/endpoint/access location/credentials or telemetry IPAM/zones. It does not fully verify ownership or deletion success. It can falsely mark cleaned and lose PSKs needed for retry. Do not claim complete cleanup or auto expiry. Explicit cleaned ID may still be selected by deploy; fix.

Required design: one host-level scheduled expiry service independent of container lifetime, record UTC created_at/expires_at = creation + 10 days and owner/runtime/tenant/deployment IDs; use trusted registry, acquire same lifecycle locks, verify exact ownership and resource IDs, plan cleanup, delete only owned resources in dependency order, confirm absence, retry failures with backoff, retain state and PSKs until successful, release reservations, then mark cleaned. Retain shared VPC/subnet/RT/VGW/controller. Handle expired pending plans, partial deployment, stopped containers and orphan resources. No deletion based solely on names, age or missing owner. Legacy resources without Owner require corroborated checkpoint and administrator migration. Scheduler needs approved durable Infoblox authorization: interactive memory-only API key cannot perform unattended CSP cleanup after shell exit. Design secret-store/tenant-scoped service credential or explicit manual follow-up; never silently store personal API keys. AWS cleanup and CSP cleanup can be separate tracked outcomes. Cost includes VPNs, EC2, storage, traffic and possible Infoblox charges; no current price estimate or quota verified.

## 12. Observed failures and fixes

| Symptom | Evidence / current status |
|---|---|
| Installer permission denied | Git mode 100644 on Windows push; `bash install-demo.sh` works. Set Git index mode 100755 (`git update-index --chmod=+x install-demo.sh`, inspect `git diff --cached --summary`). No chmod 777. |
| Docker socket permission denied | ssm-user not in effective docker group; admin test used group membership/new session. Production broker needed. |
| /var/lib permission denied | v1.1+ bootstrap parent ownership; v1.2 live installer passed. |
| /workspace chmod/write failed | Root with dropped DAC capabilities cannot write host UID 1001 mode 0700; numeric UID/GID + HOME fixed. Standalone bind mount WRITE OK. |
| getpwuid UID not found | v1.2 owner env + numeric fallback fixed; installer succeeded. |
| ModuleNotFoundError demo_launcher | Source wrapper/PYTHONPATH fixed in MVP; build smoke test. |
| InvalidCidr.InUse | Resume attempted duplicate VPN; v2.0 reuse observed successful; exact verification still incomplete. |
| OWNERSHIP BLOCK on saved new plan | Open; broad CSP discover + pending plan treated as resume. |
| Resume wrong ID after BGP timeout | Open; pending plan takes precedence over actual active state. |
| IPsec UP / BGP DOWN | Open; timeout handled as bgp-attention, root cause unresolved. |

Live examples: earlier deployment `demo-20261120-083804-7e96ef`, service `10.20.2.3`, nodes `.4/.5`, VPNs `vpn-05320c1d46563a6f5` and `vpn-01ec747d93f3a5af0`. AWS outside selected IPs `16.192.249.59` and `13.50.196.93`. AWS inside `.25.1/.26.1`, NIOS-X inside `.25.2/.26.2`, ASNs 64512/65500. Both selected tunnels reported IPSEC IS UP, AWS Status DOWN, routes 0. NIOS-X BGP neighbors configured correctly, Active, zero OPEN messages, remote router ID 0.0.0.0, update source lo2, last reset Waiting for NHT. Local BGP table only service/node /32s. Suspect next-hop/interface/route reachability; not proven root cause. Route policies do not explain zero OPENs. Inspect actual NIOS-X routing table to peer, lo2 address, tunnel configuration and CSP payload/readback; do not invent device CLI or assume access. No blind VPN recreation or ASN/PSK changes.

Read-only AWS diagnostic (host with authorized AWS role; IDs are historical):

```bash
aws ec2 describe-vpn-connections --region eu-north-1 \
 --filters 'Name=tag:DeploymentId,Values=demo-20261120-083804-7e96ef' \
 --query 'VpnConnections[].{VPN:VpnConnectionId,Tunnels:VgwTelemetry[].{IP:OutsideIpAddress,Status:Status,Message:StatusMessage,Routes:AcceptedRouteCount}}' --output json
```

Do not print raw CustomerGatewayConfiguration XML or full VPN Options because PSKs may be present. Extract only safe ASN, inside/outside addresses and status. Match selected tunnel by CIDR/outside IP, not array position.

Saved plan failure: `demo-20261125-143531-628b86`, service `10.20.3.0/24`, tunnels `169.254.27.0/30`, `.28.0/30`, dry run succeeded but plain deploy selected unrelated endpoint from `demo-20261118-142548-3a3e38`. Later actual BGP-attention deployment `demo-20261125-144424-8ac837` but plain deploy selected pending `demo-20261125-144406-c7e763`. Ownership guard stopped mutation; do not delete these historical resources without explicit authorized reconciliation.

## 13. Development priorities and acceptance criteria

P0 (before wider SE testing):
- Exact CSP discovery: enumerate supported response shapes (`result` vs `results`), pagination, match deployment-owned endpoint and access location by exact ID/name/tag and tenant; no first-item fallback. New plan ignores unrelated services; missing exact endpoint creates new only when safe; partial/multiple matches block. Persist universal service/endpoint/access location/credential IDs immediately. Post-create polling must use same exact selector. Never weaken ownership guard.
- One active deployment per runtime: atomic pointer and explicit intent (new/planned vs resume); pending plan cannot override active deployment; reject new when active exists; explicit IDs must be scoped to runtime and not cleaned; migrate ambiguous legacy state only with operator choice. Status/traffic/cleanup share selection logic.
- Global transactional allocator: reserve service and tunnel CIDRs across runtimes before mutation; revalidate plans against AWS/CSP, handle quota and exhaustion, release only after verified cleanup. Lock lifecycle before shared infrastructure mutation. Do not assume isolated workspace locks prevent cross-container races.
- VPN reconciliation: match exact DeploymentId, ManagedBy, owner/legacy evidence, CGW/VGW, selected CIDR and outside IP. Current code can reuse by name alone or sorted IDs; remove unsafe fallback. Validate PSKs and selected tunnel mapping, checkpoint each create, handle AWS errors without leaking secrets.
- Real readiness: verify API authentication, tenant identity, required NIOS-XaaS/DNS/DHCP/TD capabilities, IAM/quotas/network capacity and lock/ownership before mutations. Optional Asset Insights/TIDE/traffic capabilities separately. HTTP 403 is access denied, not proof of no license; distinguish 401, forbidden, explicitly not entitled, unavailable, unknown. Do not require specific TD/TIDE configuration if only checking entitlement. Recheck critical prerequisites at deploy time.
- BGP: investigate NHT using actual diagnostics; poll selected tunnels and expected routes; save live telemetry, return nonzero/structured resumable status on timeout; no false READY. Do not fabricate NIOS-X diagnostic API.
- Cleanup correctness and expiry as section 11. Secure credential design is prerequisite for unattended CSP deletion.
- Strong isolation: typed labels not auth, shared Docker socket/UID/IMDS/host network are security gaps. Restrict production access and ensure no cross-user API key/state access. DHCP targeting/port/MAC/IPAM isolation and effective non-root capability need live testing.

P1: improve installer idempotence (explicit reopen vs create), collision-resistant IDs, image source digest/version, fail-fast checks, executable Git metadata, `.dockerignore`, least-privilege bootstrap, safe path validation, no world-writable files, clear logs and status. Add dependency lock/SCA, resource limits, versioned docs. GUI only after backend is stable.

Regression matrix: mock CSP multiple unrelated endpoints; exact endpoint absent/present/partial/ambiguous; saved new plan then real execution; two checkpoints and stale pending plan; cleaned ID rejection; two concurrent runtimes with same pool; existing same-deployment VPN reuse vs foreign CIDR; partial resource creation and interruption; BGP timeout and telemetry ordering; cleanup API failure/retry and shared-resource retention; 10-day expiry with/without credentials; numeric UID without passwd; workspace permissions; installer same-second collision; two independent API key shells; DHCP concurrent traffic and distinct scopes; wheel/image CLI import. Use fake APIs and mocks first, then controlled live AWS/Infoblox tests only with explicit approval. Never run cloud mutations merely to test code. Report exact tests run and untested cases.

## 14. Instructions for Claude Code

Treat this file as context and acceptance criteria, not as a replacement for source inspection. Start by checking Git status/version and relevant code/tests. Explain design choices and trade-offs; distinguish observed, source-implemented, intended and proposed behavior. Prefer minimal coherent changes, regression tests and updated README/release notes. Do not expose credentials or copy raw chat history. Do not silently change AWS region, shared resources, CSP location, ASN, resource names or ownership tags. Do not delete existing resources to bypass errors. Ask for approval before live provisioning, cleanup, IAM changes or secret access. Keep backend-only MVP scope. When producing a release, verify archive contents, shell syntax, Python compile, actual CLI imports, Docker build/runtime if available, and tests; do not claim tests not executed. Include known blockers and migration steps for existing workspaces. Source of truth is the checked-out code plus authorized live observations, not historical assistant claims.

## v1.3.0 delta (supersedes older statements)
Four explicit realms: US `https://csp.infoblox.com`, EU `https://csp.eu.infoblox.com`, Sydney `https://csp.au.infoblox.com`, Stage `https://stage.csp.infoblox.com` (single source: `backend/src/demo_realm.py`; hostnames per Infoblox docs and the engineering customer-facing endpoint inventory, not `eu.csp`/`au.csp`). One canonical HTTPS portal for unified traffic and provisioning; redirects refused; no public Anycast input. Runtimes are pinned with `INFOBLOX_DEMO_REALM` (installer prompt, or the portal's step 1); config must match the pin, and plans/checkpoints store `portal_url`. Legacy checkpoints without portal metadata are treated as US. Local tests cover realm validation and mocked endpoint selection, not live API contracts. Cleanup is deliberately blocked (`demo_tool.CLEANUP_ENABLED=False`, mirrored in `demo_web`, GUI shows it disabled) until CSP deletion and AWS ownership verification are validated; the verified `cleanup_aws()` path from v2.3.0 is kept and unit-tested for re-enabling. Ten-day expiry, global allocator, verified tenant identity, BGP/NHT root cause, complete entitlement checks and strong user isolation remain open. Do not claim production readiness.

Observed 2026-12-07 (image run in WSL, Docker 29.1.3): with `--user 1000:<gid>` the process has CapEff=0 regardless of `--cap-add`, so raw sockets and binding UDP 67 fail for Python. Resolved with capability-scoped helpers (decision: dedicated helpers, not caps on Python): the backend stays capability-free; `dras` (vendored, patched to accept file caps instead of uid 0, plus a Linux 5.2+ `SIOCGSTAMP` include fix) has `cap_net_bind_service,cap_net_raw+ep` and serves DHCP; `helpers/ibdemo-dnssend` has `cap_net_raw+ep`, opens one raw socket, drops all caps + no_new_privs, builds DNS queries itself, sends only UDP 53 between private IPv4s, max 1000 pps. Containers add `NET_RAW` and `NET_BIND_SERVICE` to the bounding set only. Verified end to end in WSL on a dummy interface (tcpdump capture, DORA via fake server); not verified on the controller or against real NIOS-XaaS. `demo web` was never dispatched by the launcher until it was fixed on the same day. Never add caps to the Python interpreter or grant NET_ADMIN/privileged.

The v1.3.0 archive was built from the v1.2.0 baseline and initially overwrote the v2.3.0 GUI-lifecycle engine (selection contract, exact discovery, exit 3, verified cleanup, atomic writes). The checked-in v1.3.0 is v2.3.0 plus the realm/security deltas; when merging future archives, diff against Git HEAD first and run `tests/test_deployment_lifecycle.py`.

## Architecture review delta (2026-12-09, supersedes older statements above)
Batches 1-8 of `docs/ARCHITECTURE_ALIGNMENT_v1.3.0.md` are implemented and tested offline (about 450 tests, plus Docker checks in WSL); none is validated against live AWS or Infoblox (see `docs/LIVE_VALIDATION_CHECKLIST.md`).
- **Isolation:**
  - Workspace ports are allocated uniquely, and every portal call names its runtime (409 on mismatch).
  - Both web servers require `X-Infoblox-Demo` on POST and refuse foreign `Host`/`Origin` (`web_guard.py`).
  - Per-workspace access codes (salted hash) gate the Workspace Manager, and a per-container runtime token gates the container API. Docker group/root can still inspect containers.
- **READY:** set only after BGP, VPC routes to the service IP via the VGW, and a DNS answer (`_verify_connectivity`). The GUI shows READY only when confirmed live (`ready_verified`).
- **CSP:** lists are paged (`_limit`/`_offset`, unverified live). CREATE is checkpointed immediately (`csp_create_posted_at`). UPDATE keeps ownership tags. Every VPN reuse path checks CGW, VGW and CIDR.
- **Readiness:** PASS/FAIL/UNVERIFIED (only FAIL blocks). `doctor` emits per-check JSON (`DOCTOR-JSON`).
- **Parameters:** AWS-side values are administrator-managed (`INFOBLOX_DEMO_ADMIN_EDIT=1` to change). Service locations come from `config/service_locations.yaml`, and are stored in plans and checkpoints.
- **Legacy records** without `portal_url` are UNKNOWN REALM; `demo migrate-realm` verifies and records them.
- **Shared registry** (`demo_allocator.py`, `/var/lib/infoblox-nios-xaas-demo-shared` mounted at `/registry`): atomic service/tunnel reservations across runtimes and realms, plan leases, unique MAC prefixes, and a host-wide DHCP lock.
- **Traffic:** normal DNS never uses TIDE domains. Suspicious TIDE classes feed `suspicious-domain`. Full-demo DHCP is synthetic. DORA counts are recorded.
- **Expiry:** `expires_at` = creation + `platform.lifetime_days` (30 since 2026-12-16; was 10). The SE can extend an active deployment once from step 4 by `platform.extension_days` (20; 0 = off) via `POST /api/expiry/extend` (under the engine lock, never mid-job; recorded `extended_at`). `demo_expiry.py` runs from a systemd timer and only reports. Cleanup stays disabled (`CLEANUP_ENABLED=False`) until the CSP deletion contract and a service credential are validated (`docs/EXPIRY_AND_CLEANUP.md`).
- **`demo traffic` is the single traffic command:** discovery (fresh inventory each run), TIDE, correlation, zone/IPAM, DNS, TD, then synthetic DHCP. Zero eligible assets → DNS/TD SKIPPED, DHCP still runs; discovery failure → FAILED and never falls back to an old inventory. The Demo Center has 6 steps (no Discover/Enable services steps), its rail is on the right, and devices are collected automatically after READY.

## Traffic execution delta (2026-12-10)
The per-deployment client EC2 was never used by any code path; all traffic and the READY DNS check run from the SE's container. `platform.traffic_execution` (admin-managed) is `controller_container` by default, which launches no EC2 instance, or `dedicated_client`, which keeps the old behaviour. The mode is stored in plan and checkpoint as `traffic_execution`. A legacy record with `client_instance_id` counts as dedicated, and a recorded mode wins over config. DNS `dns_source_mode` defaults to `edns` (SEs no longer see the mode picker; administrators do). Spoof is dropped while the controller's (or, on ECS, the task ENI's) source/destination check is on (readiness card "Traffic path from this controller"; step 5 banner when spoof is configured). Whether NIOS-XaaS reports attribute EDNS-tagged queries to the asset is not verified live. Existing client instances are not terminated. Not yet validated live.
Shared VGW room (2026-12-10): `doctor` card "VPN connections on the shared VGW" and a pre-mutation deploy guard (`_vgw_vpn_room`) refuse a deploy when the VGW lacks 2 free VPN slots (default limit 10, or Service Quotas). The deployment's own VPNs are excluded. Read-only; lists holder DeploymentIds only.
Verified Access publication (2026-12-10, optional): `demo_sso.py` verifies `x-amzn-ava-user-context` (ES384, signer = configured instance ARN, AWS public key by validated kid) on every Workspace Manager request when `INFOBLOX_DEMO_AUTH=verified-access`; workspaces store `owner_sub`/`owner_email`, and a code never opens another user's workspace. Settings in `/etc/infoblox-demo/portal.env`; guide `docs/PUBLIC_ACCESS_VERIFIED_ACCESS.md`. Not validated against real Verified Access/Okta; Host-header preservation unknown.
Guided GUI and DHCP network (2026-12-11):
- **Step locking:** each rail step opens only after the previous one succeeded (`unlocked()` in `frontend/static/app.js`). An existing deployment keeps steps 3 to 5 open after key validation.
- **Traffic progress:** the full demo shows live stages from `job.stages`, parsed by `demo_web.app.traffic_stages` from the runner's `== N. stage` and mark lines.
- **DHCP network:** `demo dhcp synthetic` runs `IpamManager.apply` first (`--no-ensure-network` skips it). Both DHCP paths refuse when the relay (giaddr) is outside the demo scope (`ddi_zones.relay_scope_problem`). The default scope `10.40.0.0/24` with the controller as relay fails this check.
- **IP space name:** the deployment ID itself (`unified_demo.ip_space_name`).
Per-deployment DNS and DHCP mapping (2026-12-11):
- **Zone:** `<short id>.acmesystems.com` since 2026-12-21, was `<short id>.demo.internal` (`unified_demo.deployment_zones`).
- **DHCP scope:** derived to contain the relay (`unified_demo.dhcp_scope`). The DHCP fields are admin-only.
- **`demo map`:** writes `state/mapping.json`, shown in step 5. It runs automatically after READY, and `demo dns run` confirms the zone first.
- **Step 2:** shows four grouped rows (`checkGroups` in `app.js`).
Administrator view (2026-12-11):
- **Who is an administrator:** decided per request by the Workspace Manager (`workspace_web.is_admin`).
  - With SSO: `INFOBLOX_DEMO_SSO_ADMINS`.
  - Otherwise: the administrator code from `demo-workspace admin-code` (hash in `admin-code.json` beside the registry). It is entered under "Administrator" in the rail and kept per browser tab.
- **Forwarding:** the portal sends `X-Infoblox-Demo-Admin` to the container, which trusts it only with its runtime token. `INFOBLOX_DEMO_ADMIN_EDIT=1` still applies per container.
- **SE view:** steps 2 and 3 hide administrator detail (the per-check list; Traffic & telemetry is under Advanced). The code is not a security boundary against Docker or root users.
SE and administrator access (2026-12-14, prepared, not applied): `docs/ACCESS_AND_PERMISSIONS.md`.
- **SEs:** port forward only, through the SSM document `InfobloxDemoCenter-PortForward` (remote port fixed to 8787; `docs/iam/se-ssm-policy.example.json` denies shells and `SendCommand`).
- **Administrators:** shell through SSM Run As (`demo-admin`).
- **Service account:** the portal and expiry report run as `infoblox-demo` (drop-ins in `deploy/systemd/service-account/`), the only account in `docker`.
- **`demo-workspace start`** recreates a drifted container when idle.
Synthetic DHCP live check (2026-12-14): one client completed DORA via `dras` from the workspace container (relay = controller IP, scope 10.10.1.0/24, range .200-.220); the lease showed in the Portal minutes later. Earlier HTTP 500s on every endpoint came from a badly pasted API key (65 chars), now caught by `demo_apikey.py`. A dras request counts as success only with an ACK and a lease-file address; leases are then looked up by address (`dhcp.lease_check_seconds`). The DHCP host stays tied to its first IP space; `ipam.legacy_ip_spaces` lets a deployment reuse its tagged older `demo-demo-<id>` space.
Hourly default and acmesystems.com (2026-12-21):
- **Default schedule:** a confirmed READY deployment with the API key held repeats the full demo every hour until it expires (`demo_web.app._apply_default_schedule`, once per deployment, marker `state/schedule-default.json`; `telemetry_integration.schedule_every_minutes`, 0 = off). Stopping or replacing it is final for that deployment. hours=0 means until expiry. The key is memory-only, so after a restart the schedule waits for it.
- **Zone:** `<short id>.acmesystems.com` (`demo_scope.DEFAULT_ZONE`; a config naming `demo.internal.` is renamed). `.acmesystems.com.` is in `ALLOWED_ZONE_SUFFIXES`, written into the generated config.
DHCP ranges (2026-12-18): with several scope ranges, synthetic clients are spread round-robin; the n-th client of range k asks for its n-th address (option 50 in DISCOVER) and extra-range clients use numbers k*1000+n. Vendored dras sends -O option 50 in DISCOVER only. Not yet seen live.
Asset cap (2026-12-18): the full demo trims IP streams to `safety.max_assets_per_run` (first address of every device first; `fit_to_stream_limit`) instead of failing DNS and skipping TD; granular `dns run` still refuses. The GUI re-reads `/api/health` every 30 s so a new admin code shows the Administrator link.
DHCP lease time (2026-12-18): demo subnet gets `dhcp_config.lease_time` 28800 s (8 h) with an inheritance override; `telemetry_integration.dhcp.lease_hours` (admin, 1-168, 0 = server default) -> `ipam.lease_time_seconds`. Existing subnets are patched by the next `demo map`. Field names unverified live.
Resume (2026-12-18): `demo resume` continues the active deployment only (never a plan, never new). GUI Resume (steps 3 and 4) posts `{"resume": true}`; checks in `demo_web.RESUME_NOT_REQUIRED` (VGW room, free networks, VPN quotas) do not block it, other failed checks do.
Resume after BGP timeout (2026-12-18): `doctor`'s shared-VGW card now excludes the workspace's own active deployment (`own_active_deployment_id()`), like the deploy guard; before, 8 foreign + 2 own VPNs showed "Deployment blocked" and hid Resume in step 3.
Endpoint list path (observed live 2026-12-18): `GET /api/universalinfra/v1/endpoints/` returns 404 on csp.infoblox.com; `/endpoints` returns 200. List calls take no trailing slash (`tests/test_csp_paths.py`); reads by ID stay `/endpoints/<id>`.
Extra zones and ranges (2026-12-16): step 2 card "DNS zones & DHCP ranges" (SE-editable). Up to 4 extra zones (`telemetry_integration.zones.extra`, each prefixed `<short>.`, two demo records). Up to 4 extra ranges (`telemetry_integration.dhcp.extra_ranges`), inside the one relay-derived scope, outside .0-.3, broadcast, the relay and other ranges (`demo_scope.py`). A change on a READY deployment starts `demo telemetry -- map`; nothing is deleted when removed. Offline tests only.
Account label and inventory (2026-12-16): the SE types no customer name. Validating the key reads `GET /api/atcfw/v1/account` (`demo_account.py`, name and ID only, in `account.json` and the registry; 401 refuses the key, any other failure only warns). The response shape is unverified live. `/api/workspaces` rows carry `account_label` and non-cleaned deployments (phase, expiry), as an inventory per SE. ECS runtime (2026-12-16, code only): `INFOBLOX_DEMO_RUNTIME_BACKEND=ecs` runs each workspace as an ECS-on-EC2 awsvpc task (`demo_ecs.py`; per-workspace task definition from the base in `deploy/ecs/infoblox-demo-ecs.yaml`, matched by startedBy + `Workspace` tag, API on task IP:8787, runtime token as a RunTask override, `Host: 127.0.0.1:8787` sent by the portal). Docker stays the default. Tested only with a fake ECS API; the stack, IAM, ECR push and controller registration need approval, and the task-role scope (Option A/B) is undecided (`docs/ECS_MIGRATION_DESIGN.md`, "Switching a controller to ECS").
