# Backend MVP 1.3.0 — candidate

Multi-realm support (US, EU, Sydney, Stage) across the installer, deployment engine, traffic APIs and the Demo Center UI. Built on the v2.3.0 lifecycle-safety engine. **Not production-ready.** Cleanup is deliberately disabled.

## Infoblox realms

| Realm | Portal |
|---|---|
| US | `https://csp.infoblox.com` |
| EU | `https://csp.eu.infoblox.com` |
| Sydney | `https://csp.au.infoblox.com` |
| Stage | `https://stage.csp.infoblox.com` |

- **Hostnames corrected.** The first v1.3.0 draft used `eu.csp.infoblox.com` and `au.csp.infoblox.com`. The values above are the customer-facing realm portals per the Infoblox documentation (Universal DDI "Accessing the API", firewall requirements) and the engineering customer-facing endpoint inventory. The old values are rejected.
- **Installer pins the realm.** `install-demo.sh` asks for the realm (1–4) and pins the runtime with `INFOBLOX_DEMO_REALM`. `demo setup` writes `infoblox.realm` and `base_url` into a new `config.yaml`. An existing config for a different portal is refused, never rewritten.
- **Strict portal resolution.** `demo_realm.portal()` accepts only the four exact HTTPS URLs, and realm and `base_url` must agree. `validate()` also refuses a config that differs from the runtime's pinned realm.
- **Plans and checkpoints are realm-bound.** Both store `portal_url`. Deploy refuses to resume a deployment or execute a plan created against another portal. Legacy records without `portal_url` are treated as US.
- **One portal for all traffic.** Telemetry (Asset Insights, TIDE, DNS zones, IPAM) inherits the same portal; `telemetry_integration.tenant_url` is no longer used. TLS verification is always on and HTTP redirects are refused in every API client. CSP error messages no longer include response bodies.
- **No Anycast input.** No public Anycast address is required. The private service IP comes from the checkpoint.

## Demo Center UI (frontend + web backends)

- **Step 1 (portal install):** a required realm selector for new workspaces. Existing workspaces keep their recorded realm; a different realm is refused with a prompt to create a new workspace. Legacy workspaces without a recorded realm keep the portal in their `config.yaml`. Containers get `-e INFOBLOX_DEMO_REALM=<realm>`, and one missing the pin is recreated (only when no job is running).
- **Top bar and status:** a realm chip in the top bar. Portal facts appear in step 1 (in-container mode), the step 4 plan, and step 5 resources.
- **Step 2 (access):** a new **Infoblox portal** readiness check (deploy prerequisite). It fails clearly on an invalid config or a pin mismatch.
- **Step 3 (parameters):** **Infoblox realm** replaces the free Portal URL select. That select listed only US and EU, with no Sydney or Stage. The realm is fixed when pinned and locked while a deployment is active; saving it sets the canonical `base_url`. **DHCP IP space** was removed, because each deployment now uses `demo-<deployment id>`.
- **Step 4 (provision):** a saved plan from another realm is flagged, and only "Discard & plan again" is offered. The deploy confirmation names the portal and warns that cleanup is disabled.
- **Step 5 (status):** the cleanup card states that cleanup is disabled and that resources keep running and billing until a reviewed admin cleanup. The button is disabled, and `/api/run/cleanup` returns 409 server-side.
- **Offline preview:** regenerated (EU-pinned sample workspace, cleanup disabled).

## Engine (`backend/deployment/demo_tool.py`)

All v2.3.0 protections are retained:

- One active deployment per runtime, and a saved plan never overrides it.
- Exact CSP discovery with no first-item fallback.
- A named Threat Defense policy must exist.
- Tunnels are mapped by name, and BGP telemetry is matched by outside IP and checkpointed on every poll.
- Exit code **3** on BGP attention.
- Atomic 0600 checkpoints, and a safe lock file.

New in 1.3.0:

- **Runtime lock:** serializes deploy, plan and cleanup within a runtime, in addition to the per-deployment lock.
- **Retry safety:** CSP discovery runs for new deployments too. A retried plan whose own endpoint is still provisioning waits for it instead of POSTing a second universal service.
- **Access locations:** matched when attached to the owned endpoint. A matching site name is accepted only if it isn't attached to a different endpoint.
- **VPN reuse:** requires the expected customer gateway, VGW and inside CIDR. A mismatch (for example, a changed PoP IP) blocks with no change.
- **`doctor`:** authenticates against the selected portal and prints it.
- **Errors:** `ClientError` and `RequestException` exit 2 with a message instead of a traceback.
- **Cleanup:** `demo cleanup` refuses (`CLEANUP_ENABLED=False`) and leaves state and PSKs untouched. The verified AWS cleanup from v2.3.0 (`cleanup_aws`, `aws-cleaned` until the CSP endpoint is verifiably absent) is kept and unit-tested for re-enabling.

## Traffic and DHCP

- **DHCP target:** pinned to the deployment service IP. A configured `dhcp.server` that differs is an error.
- **IPAM space:** `demo-<deployment id>`.
- **Synthetic MACs:** the prefix is derived from the runtime ID (02:xx:xx; not collision-proof). Portal workspaces keep their per-workspace prefix.

## Build and packaging

- **Dockerfile:** copies only `backend/`, `config/`, `data/`, `vendor/` and `requirements.txt`, and installs from `requirements.txt`.
- **`.dockerignore`:** merged, so secrets, state, keys and tooling caches stay out of the build context.
- **Portal image rebuilds:** the source fingerprint now includes `data/`, `vendor/` and `requirements.txt`, so changes there trigger a rebuild.
- **Wheel:** includes all top-level modules (`demo_launcher`, `demo_identity`, `demo_realm`, `demo_workspace`, and the launchers) and the UI static assets. A wheel-only install still cannot run `deploy`, because the engine and unified runner live outside `backend/src`. The image uses the source tree.
- **Requirements files:** `requirements.txt` and `requirements-dev.txt` hold constraints, not a resolved lock file.

## Validation performed

- Full offline suite on Linux (WSL Ubuntu, Python 3.12): **327 passed, 0 failed**. That includes 49 lifecycle/realm/edns tests and 13 new web-layer tests (`tests/test_web_realms.py`).
- Python compile of all changed modules, `bash -n` on the installer and sync script, `node --check` on the UI and preview script.
- Wheel build from a clean copy, with contents verified.
- **Not tested:** Docker image build, live AWS, live Infoblox in any realm, browser UI against a live backend, concurrent runtimes.

## Outstanding (unchanged)

- Automatic ten-day cleanup: needs a scheduler and authorized durable credentials.
- CSP deletion contract and AWS ownership verification, live.
- BGP/NHT root cause.
- Central atomic network allocation across runtimes.
- API-key-to-tenant binding and complete entitlement checks.
- Strong user isolation: the shared SSM user, Docker and the instance role.
- Live testing in all four realms.

## Migration

- Existing runtimes and portal workspaces are not upgraded by building a new image. Preserve their workspaces and create new runtimes for 1.3.0.
- Existing configs whose `base_url` is one of the four portals keep working. Any other value is now rejected; set the realm in step 3 (or `infoblox.realm`) instead.
- Existing checkpoints without `portal_url` are treated as US. Resuming them from a non-US config is refused.
- `aws-cleaned` deployments from v2.3.0 stay recorded, and their networks stay reserved. Finishing their cleanup needs an administrator while cleanup is disabled.
- Do not start new cloud resources to work around old failures.
