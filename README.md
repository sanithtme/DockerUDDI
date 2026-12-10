# Infoblox NIOS-XaaS Demo — Backend MVP 1.3.0 (candidate)

**Author:** Sanith V Kumar, TME

Self-service demo automation for Sales Engineers. It provisions NIOS-XaaS (DNS, DHCP, Threat Defense) with AWS site-to-site VPN/BGP connectivity, generates demo traffic, and checkpoints every step so an interrupted run resumes. It runs on the shared Amazon Linux controller as one isolated Docker runtime per SE/demo. Drive it from the CLI or from the browser Demo Center (`frontend/`).

This is a **candidate release**. Read `RELEASE_NOTES_BACKEND_MVP_v1.3.0.md` and `CLAUDE.md` before live use. Do not use it for unattended deployments.

- **Administrators:** deploy or upgrade with [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), then work through [docs/LIVE_VALIDATION_CHECKLIST.md](docs/LIVE_VALIDATION_CHECKLIST.md).
- **Review status:** see [docs/ARCHITECTURE_ALIGNMENT_v1.3.0.md](docs/ARCHITECTURE_ALIGNMENT_v1.3.0.md) for blockers fixed and still open.

## Infoblox realms

Each runtime is pinned to one Infoblox Portal realm when it is installed. Every unified API call (provisioning, readiness probes, Asset Insights, TIDE, DNS zones, IPAM) uses that one HTTPS portal. TLS is verified, redirects are refused, and no public Anycast address is needed. The private DNS/DHCP service IP comes from the deployment checkpoint.

| Choice | Realm | Portal |
|---|---|---|
| 1 | US | `https://csp.infoblox.com` |
| 2 | EU | `https://csp.eu.infoblox.com` |
| 3 | Sydney | `https://csp.au.infoblox.com` |
| 4 | Stage | `https://stage.csp.infoblox.com` |

A deployment or saved plan created against one portal is never resumed against another. Records from before realms existed are UNKNOWN REALM until verified with `demo migrate-realm --deployment-id ID`.

The NIOS-XaaS service location is separate from the realm. SEs choose it from the administrator's list in `config/service_locations.yaml`, and it is locked once a deployment exists. AWS-side values (region, VPC and pool CIDRs, ASNs, client instance type) are administrator-managed and read-only in the Demo Center.

## Create an isolated runtime (CLI)

Docker must already be installed and reachable by the account running the installer (admin/test workflow; do not hand general SEs Docker access in production). From the repository root:

```bash
git pull --ff-only
bash install-demo.sh
```

```text
SE name: sanith
Customer/demo name: ACME Bank
1. US      (https://csp.infoblox.com)
2. EU      (https://csp.eu.infoblox.com)
3. Sydney  (https://csp.au.infoblox.com)
4. Stage   (https://stage.csp.infoblox.com)
Portal realm [1-4]: 2
```

The installer builds the versioned image if it is missing, creates `<se>-<UTC timestamp>-<random>` with its own container and 0700 workspace, and pins the realm (`INFOBLOX_DEMO_REALM`). Pulling new code does not refresh an existing image or container. Use a new image tag or rebuild, then create a new runtime, and keep the old workspace.

Enter the container with the printed `docker exec` command, then load the key without shell history:

```bash
read -rsp 'Infoblox API key: ' INFOBLOX_API_KEY; echo
export INFOBLOX_API_KEY
demo readiness                 # config, realm, CSP auth, AWS identity, shared network, TD policy
demo deploy --dry-run --new    # plan a new deployment; saves the plan, changes nothing
demo status
demo deploy                    # after review: executes the saved plan, or resumes the active deployment
demo traffic --dry-run         # after DEMO READY: preview the run
demo traffic                   # discovery, correlation, DNS, Threat Defense and synthetic DHCP in one command
```

## Browser workflow (Demo Center)

- **Per-runtime UI:** `demo web start` inside a runtime. It binds to `127.0.0.1:8787`; reach it through SSM port forwarding.
- **Host portal:** `workspace_web`. It installs workspaces from the browser, and the SE picks the realm in step 1. Each workspace gets an **access code**, shown once; it is needed to open the workspace, and other SEs' workspaces are not listed. Lost codes: `demo-workspace issue-code NAME`.

Either way, the backend stays authoritative for every gate. See `frontend/README.md`. Never open the port in a security group.

## Lifecycle rules

- **One active deployment per runtime.** Plain `demo deploy` resumes the active deployment. With nothing active, it executes the saved plan. A saved plan never overrides an active deployment.
- **`--new`** creates a fresh deployment ID, service network and tunnel /30s. It is refused while a deployment is active, and it never adopts an existing endpoint. Do not use `--new` to resume.
- **Exact ownership.** CSP endpoints and access locations match only by this deployment's name or tag, and unrelated services are ignored. A retried plan waits for its own provisioning endpoint instead of creating a second one. A VPN is reused only if it matches the expected CGW, VGW and inside CIDR; anything else blocks with no change.
- **Locks.** A runtime lock serializes deploy, plan and cleanup. A per-deployment lock prevents concurrent mutation.
- **Atomic 0600 checkpoints.** Unreadable state is reported, never guessed.
- **READY means it works end to end.** Every selected tunnel UP with routes, the VPC routing to the service IP through the VGW, and a DNS answer from the service IP. Anything less keeps state as `bgp-attention` (connectivity attention) and exits **3**. The Demo Center shows READY only when it is confirmed live.
- **Shared network reservations.** Service networks and tunnel CIDRs are reserved atomically in a registry shared by every runtime and realm on the controller (`/var/lib/infoblox-nios-xaas-demo-shared`, mounted at `/registry`).
- **Honest readiness.** Each check is PASS, FAIL or UNVERIFIED; only FAIL blocks. API access is never presented as a licence.
- **Cleanup is disabled in this release.** It stays off until the CSP deletion contract and AWS ownership checks are validated. Checkpoints and PSKs are preserved. Resources keep running (and billing) until an administrator performs a reviewed cleanup.
- **Ten-day lifetime is reported, not enforced.** Deployments record `expires_at`, and a host timer writes an expiry report. Nothing is deleted automatically; see [docs/EXPIRY_AND_CLEANUP.md](docs/EXPIRY_AND_CLEANUP.md).

## Status symbols

```text
✓ confirmed   ⠋ running   ○ pending   ⚠ attention/resumable   ✗ failed
```

A stage is never marked ✓ just because it was attempted. `demo status` shows the saved checkpoint and lock state, not a live cloud check.

## Development

```bash
python -m pip install -r requirements-dev.txt
python -m pytest            # Linux/WSL: the deployment engine needs fcntl
python -m pip_audit -r requirements.txt
```

After editing `frontend/static/`, run `./scripts/sync_frontend.sh` and `python scripts/build_preview.py`. The requirements files are constraints, not a lock file. Scan the image and OS packages separately.

## Security

The runtime runs as a non-root user with no effective capabilities. Raw-socket and UDP 67 traffic goes only through two binaries with file capabilities:
- `dras`: DHCP.
- `ibdemo-dnssend`: spoof-mode DNS. It drops its capability after opening one socket, and sends only UDP 53 between private addresses. The default DNS mode is `edns`, which needs no helper; spoof traffic is dropped by AWS while the controller's source/destination check is on.

Demo traffic runs from the SE's runtime on the controller (`platform.traffic_execution: controller_container`, the default); no client EC2 is launched. An administrator can choose `dedicated_client` to launch a per-deployment t3.micro client instead.

The container adds just `NET_RAW` and `NET_BIND_SERVICE` to its bounding set.

To publish the Demo Center as a URL with Infoblox SSO instead of SSM port forwarding, see `docs/PUBLIC_ACCESS_VERIFIED_ACCESS.md` (AWS Verified Access with Okta; the portal verifies the signed identity on every request and binds each workspace to its creator).

In the Demo Center, workspaces are protected by per-workspace access codes, and each container's API by a runtime token only the Workspace Manager holds. Both web servers refuse cross-site requests and DNS rebinding. Typed SE names are still labels, and the shared SSM user, Docker access, host networking and the instance role do not give strong tenant isolation: anyone in the `docker` group or with root can inspect containers. Do not expose the controller to mutually untrusted users. Never put credentials in Git, the image build context, config or logs. CSP error messages omit response bodies.

## Repository layout

```text
backend/        deployment engine, traffic/telemetry, web backends
frontend/       Demo Center UI (synced into backend/src/*/static) + offline preview
helpers/        ibdemo-dnssend (capability-scoped spoof-DNS sender, built into the image)
vendor/dras/    Infoblox DHCP Relay Agent Simulator (built into the image with file capabilities)
config/         configuration templates; service_locations.yaml (administrator-maintained)
deploy/        systemd units for the host expiry report
docs/          deployment, live validation, expiry and cleanup, architecture alignment
tests/          offline tests with fake AWS/CSP/DHCP
install-demo.sh, Dockerfile, requirements*.txt
```
