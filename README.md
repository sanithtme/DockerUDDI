# Infoblox NIOS-XaaS Demo — Backend MVP 1.3.0 (candidate)

**Author:** Sanith V Kumar, TME

Self-service demo automation for Sales Engineers. It provisions NIOS-XaaS (DNS, DHCP, Threat Defense) with AWS site-to-site VPN/BGP connectivity, generates demo traffic, and checkpoints every step so an interrupted run resumes. It runs on the shared Amazon Linux controller as one isolated Docker runtime per SE/demo. Drive it from the CLI or from the browser Demo Center (`frontend/`).

This is a **candidate release**. Read `RELEASE_NOTES_BACKEND_MVP_v1.3.0.md` and `CLAUDE.md` before live use. Do not use it for unattended deployments.

## Infoblox realms

Each runtime is pinned to one Infoblox Portal realm when it is installed. Every unified API call (provisioning, readiness probes, Asset Insights, TIDE, DNS zones, IPAM) uses that one HTTPS portal. TLS is verified, redirects are refused, and no public Anycast address is needed. The private DNS/DHCP service IP comes from the deployment checkpoint.

| Choice | Realm | Portal |
|---|---|---|
| 1 | US | `https://csp.infoblox.com` |
| 2 | EU | `https://csp.eu.infoblox.com` |
| 3 | Sydney | `https://csp.au.infoblox.com` |
| 4 | Stage | `https://stage.csp.infoblox.com` |

A deployment or saved plan created against one portal is never resumed against another. Records from before realms existed are treated as US.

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
demo traffic --dry-run         # after DEMO READY
```

## Browser workflow (Demo Center)

- **Per-runtime UI:** `demo web start` inside a runtime. It binds to `127.0.0.1:8787`; reach it through SSM port forwarding.
- **Host portal:** `workspace_web`. It installs workspaces from the browser, and the SE picks the realm in step 1.

Either way, the backend stays authoritative for every gate. See `frontend/README.md`. Never open the port in a security group.

## Lifecycle rules

- **One active deployment per runtime.** Plain `demo deploy` resumes the active deployment. With nothing active, it executes the saved plan. A saved plan never overrides an active deployment.
- **`--new`** creates a fresh deployment ID, service network and tunnel /30s. It is refused while a deployment is active, and it never adopts an existing endpoint. Do not use `--new` to resume.
- **Exact ownership.** CSP endpoints and access locations match only by this deployment's name or tag, and unrelated services are ignored. A retried plan waits for its own provisioning endpoint instead of creating a second one. A VPN is reused only if it matches the expected CGW, VGW and inside CIDR; anything else blocks with no change.
- **Locks.** A runtime lock serializes deploy, plan and cleanup. A per-deployment lock prevents concurrent mutation.
- **Atomic 0600 checkpoints.** Unreadable state is reported, never guessed.
- **Readiness means BGP.** IPsec UP alone is not enough: BGP must be UP with learned routes on the selected tunnels. A timeout keeps state as `bgp-attention` and exits **3**.
- **Cleanup is disabled in this release.** It stays off until the CSP deletion contract and AWS ownership checks are validated. Checkpoints and PSKs are preserved. Resources keep running (and billing) until an administrator performs a reviewed cleanup. There is no automatic ten-day expiry.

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
- `ibdemo-dnssend`: spoof-mode DNS. It drops its capability after opening one socket, and sends only UDP 53 between private addresses.

The container adds just `NET_RAW` and `NET_BIND_SERVICE` to its bounding set.

Typed SE names are labels, not authentication. The shared SSM user, Docker access, host networking and the instance role do not give strong tenant isolation, so do not expose the controller to mutually untrusted users. Never put credentials in Git, the image build context, config or logs. CSP error messages omit response bodies.

## Repository layout

```text
backend/        deployment engine, traffic/telemetry, web backends
frontend/       Demo Center UI (synced into backend/src/*/static) + offline preview
helpers/        ibdemo-dnssend (capability-scoped spoof-DNS sender, built into the image)
vendor/dras/    Infoblox DHCP Relay Agent Simulator (built into the image with file capabilities)
config/         configuration templates
tests/          offline tests with fake AWS/CSP/DHCP
install-demo.sh, Dockerfile, requirements*.txt
```
