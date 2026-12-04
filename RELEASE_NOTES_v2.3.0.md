# Release notes: v2.3.0 (GUI-only SE workflow + lifecycle safety)

SEs work only in the browser (Demo Center). These changes make the backend safe to drive from GUI buttons, and stop the GUI from steering SEs into known engine failures.

## Deployment engine (`backend/deployment/demo_tool.py`)

| Area | Before | Now |
|---|---|---|
| Deployment selection | A saved dry-run plan overrode the active deployment; `--new` left a stale plan behind (wrong-ID resume, ownership block) | One active deployment per runtime. Resume always targets the active deployment, and a stale plan is ignored with a warning. With nothing active, plain `deploy` executes the saved plan as a new deployment. `--new` is refused while a deployment is active and discards any saved plan. Explicit IDs must be recorded in this workspace; cleaned IDs are refused. The plan is removed as soon as the deployment is checkpointed. |
| CSP discovery | Took whatever single endpoint / first access location the tenant returned | Exact match by owned name or tag. Handles `results` lists and single-object `result` responses. Two owned matches block. Unrelated services are ignored, never adopted. Post-create polling uses the same selector. CSP endpoint, universal service and access location IDs are checkpointed. A recorded endpoint that disappears is not silently recreated. |
| Tunnel update | Primary/secondary taken by array position | Matched by name (`Pri`/`Sec`), falling back to physical path; ambiguity blocks |
| Security policy | Fell back to default, then to the first policy | A named policy must exist (error lists available names); otherwise the tenant default is used; no "first policy" fallback |
| BGP readiness | Read `VgwTelemetry[0]`; on timeout saved `bgp-attention` but exited 0 | Telemetry matched to the selected tunnel by outside IP, and the outside IP by inside CIDR. Telemetry is checkpointed on every poll. A timeout exits with code **3** (attention), so no telemetry config is generated. |
| VPN reuse | Could adopt deployment VPNs by sorted ID | Positional fallback removed |
| Cleanup | Ignored AWS errors, marked `cleaned` and deleted PSKs regardless; never touched CSP | Each resource is checked for this deployment's tags before deletion and verified gone afterwards. Any failure keeps the phase and PSKs, records `cleanup_errors` and exits non-zero. On success the phase becomes `aws-cleaned`, and becomes `cleaned` only once the CSP endpoint is verifiably absent (exit 3 until then). Networks stay reserved until `cleaned`. Cleanup holds the deployment lock. |
| State and locks | Non-atomic writes; corrupt JSON silently skipped; lock file truncated before flock; shared infra touched before the lock was taken | Atomic 0600 writes with `last_updated_at`; unreadable state is reported (and refused for explicit IDs); lock opened `a+` and the PID written after flock; deploy locks before `Platform.shared()` |

The CSP universal service is still **not deleted by this tool**: no approved delete API is used. It must be removed in the Infoblox Portal, after which the GUI's **Verify & finish cleanup** completes the cleanup.

## Web backends

- `demo_web`:
  - `/api/state` adds `pending_plan` and `cleanup_pending`.
  - Inactive phases are `cleaned` and `aws-cleaned`.
  - Access checks distinguish 401 / 403 / 404 / 5xx (a 403 is not reported as a missing licence).
  - Cleanup can finish an `aws-cleaned` deployment.
  - CSP reconciliation is shape-tolerant.
- Portal containers (`demo_workspace.docker_args`) now match `install-demo.sh`:
  - `--network host`
  - `--user <uid:gid>` with `HOME=/workspace`
  - `--cap-drop ALL --cap-add NET_RAW`
  - per-workspace web UI on `127.0.0.1:<port>`

  Existing containers with the old flags (bridge network, root user) are recreated on the next install/open unless a job is running. Workspace state is bind-mounted and kept.
- The image is labelled with a source fingerprint, and the installer rebuilds it when the source changes, so a `git pull` reaches GUI-only users.
- Added `.dockerignore`: `.git`, venvs, scanner/IDE caches, local state, secrets and local config are no longer copied into the image.

## GUI

- Step 2 is now "API key & access", and failures explain what 401/403/404 mean.
- After a dry run, step 4 offers **Deploy this plan** and **Discard & plan again** (no stale plans).
- The cleanup confirmation lists what is and isn't deleted. Step 5 shows **Verify & finish cleanup** while the CSP service remains.
- Exit code 3 is shown as **Attention**, not failure.

## Migration for existing workspaces

1. Rebuild/recreate happens automatically when an SE opens the workspace in the portal. No state is deleted.
2. Workspaces holding both an active deployment and a stale `.pending-plan.json` (for example the November 2026 failures) now resume the active deployment and print a warning. Remove the stale plan only after confirming it is not needed.
3. Deployments cleaned by the old code may still have CSP services and recorded `cleaned` phases. Reconcile those in the Infoblox Portal manually.

## Tests

- New `tests/test_deployment_lifecycle.py`: 23 tests with fake AWS/CSP clients covering selection, discovery, tunnel mapping, policy selection, telemetry matching, cleanup outcomes and locking.
- Full suite: 296 tests pass on Linux (Python 3.12, WSL Ubuntu).

## Not tested / still open

- **No live AWS or Infoblox tests were run.** Both CSP response shapes are handled, but the real response shape and pagination of `/api/universalinfra/v1/endpoints/` and `/accesslocations` still need confirming against approved API documentation or sanitized responses.
- Portal container changes (host networking, numeric user) and image fingerprint rebuilds were not exercised against a real Docker daemon.
- Still open from the P0 list:
  - global transactional CIDR allocator across runtimes
  - 10-day expiry service and a durable credential for unattended CSP cleanup
  - CSP deletion
  - the root cause of BGP NHT
  - IAM/quota readiness
  - DHCP isolation (port 67, MAC namespace, per-deployment scopes)
  - authenticated SE identity instead of self-declared labels
