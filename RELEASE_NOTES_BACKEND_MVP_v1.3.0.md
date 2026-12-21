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
- **Offline preview:** regenerated (EU-pinned sample workspace, cleanup disabled, sample inventory and run results).
- **New step 6, Discover devices:**
  - The Asset Insights inventory: totals, breakdown by discovery source and device type, and a filterable device table.
  - The TIDE snapshot: categories and sample domains.
  - Buttons to refresh devices, fetch TIDE, or prepare both.
- **Services (now step 7):** adds "Query it as devices" for the demo zone (`zones test`) and "Read leases" for the DHCP network (`ipam leases`).
- **DNS traffic:**
  - A device-identity selector: device IP via the spoof helper, EDNS tag, controller, or bind. Each mode states plainly how the portal will attribute the queries and whether the helper is ready.
  - A one-device test query.
  - Recent run results.
- **Threat Defense:** the same identity selector, the threat domains in play, and recent results.
- **DHCP:** shows the real path (`dras` or built-in relay, relay address, per-deployment IP space, MAC prefix), adds lease read-back, and lists recent clients with their result and lease.
- **Results:** come from the run ledger through a new read-only `GET /api/insights`. It is locked until an API key is configured, and excludes DHCP command lines and tool output. Spoof runs are labelled "sent", not "answered", because no reply is observed.
- **Validation:** every new action is checked server-side. Identity modes come from a fixed set, test queries only for devices in the local inventory with valid DNS names, and counts are bounded.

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
- **Shared network allocation across realms:** all realms share one AWS account, VPC, route table and VGW, so service and tunnel networks must be unique across every realm, or BGP routes overlap. The allocator never filters by realm: it treats as used every service network tagged on our customer gateways and client instances, every tunnel CIDR on any VPN in the account, and every network in this runtime's own checkpoints. Regression tests now pin this.
- **Saved plans revalidated:** a dry-run plan is visible only to its own runtime. Before it is executed, its service network and tunnel CIDRs are re-checked against AWS. If another deployment in any realm has taken one since, deploy refuses before any Infoblox or AWS change and asks for a new plan.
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

- Full offline suite on Linux (WSL Ubuntu, Python 3.12): **346 passed, 0 failed**. That includes 49 lifecycle/realm/edns tests, 20 new web-layer tests (`tests/test_web_realms.py`, `tests/test_web_insights.py`) and 11 helper tests (`tests/test_traffic_helpers.py`). The helper tests compile the real `ibdemo-dnssend` and verify its packets and checksums with scapy.
- Python compile of all changed modules, `bash -n` on the installer and sync script, `node --check` on the UI and preview script.
- Wheel build from a clean copy, with contents verified.
- **Docker image built and run in WSL** (Docker Engine 29.1.3, Ubuntu 24.04), with no API key and no AWS or Infoblox calls:
  - **Image:** 332 MB (rebuilt 2026-12-09 with the discovery and traffic views). Contains only `backend/`, `config/`, `data/`, `vendor/` and `requirements.txt`: no `.git`, state, secrets, keys or local config.
  - **Installer:** the real `./install-demo.sh`, run as a non-root user with realm EU, passed every preflight. The container runs as uid 1000, host network, `--cap-drop ALL` plus only the helper capabilities (see below), not privileged. The workspace is 0700, `config.yaml` is 0600 and contains `realm: eu` with `https://csp.eu.infoblox.com`.
  - **CLI:** `demo status` works. `demo readiness` without a key gives a clean error (exit 2). A config switched to another realm is refused. `demo cleanup` refuses and leaves the checkpoint byte-for-byte unchanged. `demo deploy` against a checkpoint from another realm is refused before any AWS call.
  - **Browser UI:** `demo web start` binds `127.0.0.1` only. It reports the pinned realm, answers 409 to cleanup and 400 to a realm change, and serves the realm selector.
  - **Discovery and traffic views** on a seeded workspace (sample inventory, TIDE snapshot, run ledger, ready checkpoint), with a placeholder key held in memory only:
    - `/api/insights` returns `{"locked": true}` until a key is set. It then returns the expected counts and run results, without DHCP command lines or tool output.
    - Every invalid request is refused before a job starts: 409 without a ready deployment, 412 without a key, and 400 for an unknown device, bad DNS name, bad query type, bad identity mode or bad lease operation.
    - The real UI, run headless (jsdom) against the container, renders steps 5–8 from live API responses with no script errors and only GET requests.
  - **Portal path:** a container started by `demo_workspace.docker_args()` pinned to Stage comes up healthy, shows no drift and writes the Stage config.
- **Not tested:** live AWS, live Infoblox in any realm, the browser UI driven by a person against a live backend (only the headless run above), concurrent runtimes, the image on the Amazon Linux controller.

## Step 3 and portal commands

- **Save and continue to Provision.** Step 3 has a footer button that saves unsaved parameters (or creates `config.yaml`) and opens step 4. It reads "Continue to Provision" when nothing changed, and stays on step 3 with the errors listed when saving fails.
- **Shared AWS connection summary.** The AWS and VPN & BGP cards fold into one read-only card when all their fields are administrator-managed: AWS region, demo client instance type and both ASNs, with why they are fixed. Each deployment's own service network, tunnels, customer gateways and VPNs are still chosen automatically. With `INFOBLOX_DEMO_ADMIN_EDIT=1` the editable cards return.
- **`demo-portal` and `demo-workspace` are installed commands.** They were documented but not declared in `pyproject.toml`, so `pip install -e .` did not create them. Both now resolve in editable and wheel installs; `tests/test_console_scripts.py` guards the declarations.
- **Starting the GUI on the controller:** `demo-portal --host 127.0.0.1 --port 8787` on the controller, and the SSM port forward from the SE's own workstation (the SSO profile exists only there).
- **Tests:** 464 passed offline. Step 3 checked headless (jsdom) for the locked, admin-edit and failed-save cases.

## Traffic runs from the controller runtime; no client EC2 by default

- **Why the client EC2 existed:** each deployment launched a t3.micro "demo client" with `ibdig`, but no code ever used it. Every traffic stage and the READY DNS check already ran from the SE's container on the controller.
- **New setting `platform.traffic_execution`** (administrator-managed, step 3 "Traffic runs from"):
  - `controller_container` (default): no EC2 instance, security group, AMI lookup or PassRole. Checkpoint phase `client-ready` now means "Route propagation".
  - `dedicated_client`: the previous behaviour.
  - The mode is stored in the plan and checkpoint. A record with a `client_instance_id` counts as `dedicated_client`, and a recorded mode wins over config, so existing deployments keep their client. Nothing is terminated.
- **DNS source mode default is `edns`.** Spoof mode sends from device IPs, which AWS drops while the controller's source/destination check is on. Existing workspace `config.yaml` files keep their current mode until it is changed in step 3.
- **New readiness card "Traffic path from this controller"** (IMDSv2 plus `ec2:DescribeInstanceAttribute`):
  - PASS when the controller is in the shared subnet.
  - FAIL only for spoof mode with the source/destination check on.
  - UNVERIFIED otherwise.
- **IAM example:** adds `DescribeInstanceAttribute`. Launch, AMI and PassRole permissions move to `DedicatedClientOnly*` statements; terminate and delete stay tag-scoped for legacy cleanup.
- **Status, GUI and confirmation** show where traffic runs. The deploy confirmation says "No EC2 instance is launched" in the default mode.
- **Tests:** 482 offline, including `tests/test_traffic_execution.py`. Not tested live: no deployment has run in `controller_container` mode on the controller yet (`docs/LIVE_VALIDATION_CHECKLIST.md` R8, T0).

## Demo Center as a URL with Infoblox SSO (AWS Verified Access)

- **Optional publication** through an AWS Verified Access network-interface endpoint with an Okta (OIDC) trust provider. Set up with `docs/PUBLIC_ACCESS_VERIFIED_ACCESS.md`, `deploy/systemd/portal.env.example` and the `sso` extra (`pip install -e ".[sso]"`, PyJWT with cryptography).
- **Every request is verified** (`demo_sso.py`): the ES384 signature of `x-amzn-ava-user-context` against AWS's public key, the `signer` must be the configured instance ARN, a header expiry is enforced, and the key ID cannot steer the key URL. Optional email-domain allowlist and administrator list.
- **Workspaces belong to their creator** (Okta `sub`). Another user cannot list or open them, even with the access code. Pre-SSO workspaces are claimed with their access code. `demo-workspace clear-owner` hands one over.
- **Default unchanged:** without `/etc/infoblox-demo/portal.env` the portal stays localhost-only with access codes.
- **Portal service:** `deploy/systemd/infoblox-demo-portal.service` reads the optional settings file.
- **Tests:** 510 offline, including `tests/test_sso.py` with tokens signed in the documented format. Not tested against a real Verified Access instance or Okta (checklist V1 to V5).

## Shared VGW VPN check

- **New step 2 card "VPN connections on the shared VGW"** (read-only, `ec2:DescribeVpnConnections`). It counts live VPN connections on the shared gateway against its per-gateway limit, which is 10 by default (or the value Service Quotas reports, if readable). FAIL when fewer than 2 slots are left; the detail lists the DeploymentIds holding them, for the administrator's reviewed cleanup.
- **Deploy checks it before creating anything.** Previously a full gateway (`VpnConnectionLimitExceeded`) failed after the NIOS-XaaS service had been created. Now a real deploy stops first with "This run made no changes". A dry run only warns and still saves the plan. A resume does not count the deployment's own VPNs.
- **Tests:** 489 offline. Not run against live AWS.

## Service locations for the US, EU and Sydney realms

`config/service_locations.yaml` now lists 13 AWS service locations for each of the US, EU and Sydney realms, instead of Frankfurt alone (US) and empty lists (EU, Sydney). The names come from the NIOS-XaaS engineering on-call guide and the Infoblox release notes, with the source next to each entry.

- **Defaults.** The first name of a realm is the default for a new workspace: AWS Europe (Frankfurt) for US, AWS Europe (London) for EU, AWS Asia Pacific (Sydney) for Sydney.
- **Stricter for EU and Sydney.** A realm with a list accepts only its names, so EU and Sydney SEs can no longer type an unlisted name. The administrator adds names to the file.
- **Not listed:** the Google Cloud locations, until a deploy through the AWS Cloud VPN to one is tested. Stage stays empty.
- **Not verified:** only AWS Europe (Frankfurt) in the US portal has been used live. A portal may still refuse a listed name; the location of a deployment that created nothing can then be changed.
- **Controller:** the file is part of the image, so it applies after a pull, an image rebuild and `demo-workspace start`.

## Separate SE and administrator access on the controller (prepared, not applied)

- **Why:** every SSM shell ran as `ssm-user`, which is in the `docker` group, and the test SSO role was AWSAdministratorAccess. Any SE with a shell could stop or start any container, read every workspace and issue the administrator code.
- **New guide:** `docs/ACCESS_AND_PERMISSIONS.md`, with the target model, AWS and controller steps, checks and rollback.
- **SSM document** `deploy/ssm/InfobloxDemoCenter-PortForward.json`: a port forward whose remote port is fixed to 8787.
- **`docs/iam/se-ssm-policy.example.json`** now allows only that document, with `ssm:SessionDocumentAccessCheck`. It denies every other session document and `ssm:SendCommand`, so SEs get no shell.
- **New `docs/iam/admin-ssm-policy.example.json`:** shell plus port forward on the controller, and start or stop of the controller. Administrators use SSM Run As (`SSMSessionRunAs = demo-admin`).
- **Service account:** systemd drop-ins `deploy/systemd/service-account/{portal,expiry}.conf` run the portal and the expiry report as `infoblox-demo` from `/opt/infoblox-demo`. Only that account is in the `docker` group and owns `/var/lib/infoblox-nios-xaas-demo*`.
- **`demo-workspace start` now recreates an out-of-date container**, for example an older image or another uid:gid, keeping its files, customer and realm. It never does so while a job runs. Previously it only restarted the old container, so "stop, then start" did not pick up a new image.
- **Tests:** `tests/test_access_permissions.py`. Nothing applied to AWS or a controller.

## Deploy output no longer says "OK" for a check that failed

- **A BGP timeout** now ends with `⚠ TIMED OUT: Waiting for selected IPsec/BGP tunnels …`. It previously printed `OK …`, which only meant the wait had ended.
- **The route check** prints `⚠ NOT CONFIRMED` when the VPC has no route to the service IP. **The DNS check** prints `⚠ NO ANSWER` when the service IP does not answer.
- The deployment result is unchanged: any of these still leaves it in "Connectivity attention required", resumable from step 4.
- `docs/DEPLOYMENT.md` now enables Docker at boot (`sudo systemctl enable --now docker`).
- **Tests:** two new cases in `tests/test_deployment_lifecycle.py`.

## Mapping after READY in the backend; clearer device counts and DHCP totals

- **Mapping runs in the backend.** A `demo deploy` that ends READY now runs `demo map` itself (DNS zone and DHCP
  scope on the deployment's NIOS-XaaS service). A mapping problem is reported but does not undo READY; "Map now"
  or `demo map` retries. The browser's automatic mapping stays as a fallback for deployments that became READY
  earlier, and now retries every 10 minutes instead of only once per browser.
- **Mapping shown for the older IP space.** Step 5 hid a mapping recorded under this deployment's older
  `demo-demo-<id>` IP space; it is now shown.
- **Device counts reworded.** Discovery reports "N with a usable private IP (used for DNS and Threat Defense); M
  with a MAC (not used: DHCP traffic uses synthetic clients)" instead of "DNS-eligible / DHCP-eligible".
- **DHCP tab "Latest run"** totals only the newest run, split by exchange; each DHCP result carries a run id.
- **DNS tab "Demo zone only"** fills Custom domains with this deployment's zone records.

Tested offline only (fake APIs, mocked deploy); not yet run on the controller.

## Traffic module tabs as buttons (2026-12-16)

- Full demo, DNS queries, Threat Defense and DHCP are outlined pill buttons, filled green when selected.

## Hourly full demo by default; demo zone acmesystems.com (2026-12-21)

- **Symptom:** no Threat Defense or DNS activity in the Infoblox Portal for 48 hours. Traffic ran only when the SE
  pressed Run or set a repeating schedule by hand.
- **Default schedule:**
  - Once a deployment is confirmed READY and the API key is held, the workspace repeats the full demo (discovery, DNS,
    Threat Defense, synthetic DHCP) every hour until the deployment expires. The first run starts on the next timer tick
    (within about 20 s; it waits for a running job to end).
  - The SE can change it in step 5: Stop schedule, then pick Repeat and For on any run. A stopped or replaced default
    is not re-created for that deployment; a new deployment gets the default again.
  - Administrators set `telemetry_integration.schedule_every_minutes` (60, 480, 720 or 1440; 0 = no default).
  - "Until the deployment expires" now follows the real expiry (30 days, plus an extension), not a fixed 10 days.
  - Choosing Repeat on any card while a schedule runs no longer greys out Start: it asks "Replace the current
    schedule?" and replaces it. A workspace still has one schedule at a time.
- **Limit (unchanged):** the API key is held only in the workspace process memory. After a container or task restart
  (for example an image update), the schedule shows "Enter and validate the Infoblox API key first" and waits until
  the SE enters the key again. Storing a key for unattended runs needs an approved credential design.
- **Demo zone:** each deployment's zone is now `<short id>.acmesystems.com` (was `<short id>.demo.internal`), with the
  records `host1` and `host2`.
  - A workspace config that still names `demo.internal.` gets the new name.
  - `.acmesystems.com.` is added deliberately to the zone manager's allowed suffixes; other public names stay refused.
    The zone is served only by the deployment's own NIOS-XaaS DNS host, which only the demo traffic queries.
  - The next `demo map` (automatic after READY, or from step 5) creates the new zone. The old `<short id>.demo.internal`
    zone is left as it is: remove it in the Infoblox Portal when no longer needed.
- **Tests:** `tests/test_traffic_schedule.py` (DefaultSchedule), `tests/test_extra_zones_ranges.py`, `tests/test_mapping.py`.
  Offline only; not yet seen live.

## Synthetic DHCP leases in every range (2026-12-18, observed live)

- **Symptom:** the extra range `10.10.1.150-10.10.1.160` was created, but all 5 synthetic clients kept their leases in the default range `.200-.220`.
- **Cause:** a client asks for "any address". The server filled the first range, and the same 5 MACs renewed the same leases on every run.
- **Fix:** with more than one range, synthetic clients are spread over the ranges round-robin.
  - The n-th client of a range asks for that range's n-th address: DHCP option 50 in DISCOVER, RFC 2131 4.3.1.
  - The server stays in charge. If the address is taken, it offers another, and the address actually leased is recorded.
  - Clients of the default range keep their numbers and leases. Clients of the k-th extra range are new clients numbered `k*1000+n` (for example `demo-dhcp-1001`), so the server has no older lease to hand back to them.
  - Discovered assets never send option 50.
- **dras:** the vendored `dras` is patched so an option 50 given with `-O` goes into the DISCOVER only (`discover_only`). Its REQUEST already carries the offered address, so option 50 is never sent twice.
  - The patch compiles.
  - It was not exercised against a DHCP server: on one host `dras` binds the server port itself.
- **Rebuild needed:** the image has to be rebuilt for the `dras` patch. The built-in native client sends the same preference.
- **Tests:** `tests/test_dhcp_ranges.py`. The fake DHCP server now honours a free requested address in DISCOVER.

## Full demo fits the asset cap; Administrator link without reload (2026-12-18, observed live)

- **Symptom:** `demo traffic` failed the Normal DNS step and skipped every Threat Defense scenario. The error was "727 distinct IP stream(s) selected, above safety.max_assets_per_run=500".
- **Cause:** 500 Asset Insights devices had 727 addresses between them, and each address is one IP stream.
- **Fix:** the full demo now trims the run to the cap (`generators.dns.fit_to_stream_limit`) instead of refusing.
  - Every device's first address is kept, then extra addresses until the cap is reached.
  - The step prints how many streams were left out.
  - The cap itself is unchanged. The granular `demo dns run` still refuses; it has `--limit` and `--chunk-size` for that.
- **Administrator link:** the Demo Center re-reads `/api/health` every 30 s. An administrator code issued after the page loaded now shows the **Administrator** link in the rail without a reload.
- **Tests:** `tests/test_stream_limit.py`.

## DHCP lease time 8 hours (2026-12-18)

- **What changed:** the demo subnet now carries its own DHCP lease time, 8 hours by default (`dhcp_config.lease_time` = 28800 s).
  - It is sent with an inheritance override, so the IP space or server default (often 1 hour) does not replace it.
  - Synthetic DHCP clients never release their leases, so a lease now stays visible in the Infoblox Portal for 8 hours.
- **Setting:** `telemetry_integration.dhcp.lease_hours`. It is administrator-managed and appears in the GUI under Advanced.
  - Range 1–168 hours; 0 keeps the server default.
  - It becomes `ipam.lease_time_seconds` in the generated telemetry config.
- **Existing deployments:** the next mapping run updates their subnet. That is "Check mapping" in step 4, a DHCP run, or `demo map`.
  - The PATCH sends only `dhcp_config.lease_time` and its override. Echoing the subnet's read-back `dhcp_config` was refused live with HTTP 400 "The field abandoned_reclaim_time cannot be set".
  - A refused lease time is reported as a note and never fails the DHCP network step.
  - Leases already handed out keep their old length until they are renewed.
- **Not verified live:** the field names follow the Universal DDI IPAM subnet schema, but they have not been tested against a live tenant. Check the lease's end time in the Portal after the next DHCP run.
- **Tests:** `tests/test_dhcp_lease_time.py`. `tests/test_ipam.py` now expects the lease fields in the subnet body.

## `demo resume` and Resume in the GUI (2026-12-18)

- **CLI:** `demo resume [--deployment-id ID]` continues the workspace's active deployment from its last checkpoint.
  - It never runs a saved plan and never starts a new deployment.
  - It refuses a cleaned or unknown ID, and refuses when several deployments are active. In each case it makes no changes.
  - After DEMO READY it maps the DNS zone and DHCP scope, as `demo deploy` does.
- **GUI, step 3:** an existing deployment now shows **Resume deployment** even when checks fail that only matter for a new deployment:
  - VPN connections on the shared VGW;
  - free service networks and tunnel ranges;
  - VPN and customer gateway quotas.

  Any other failed check shows "Resume blocked" and names the check.
- **Backend enforcement:** `POST /api/run/deploy {"resume": true}` enforces the same rule (`demo_web.RESUME_NOT_REQUIRED`). It requires an active deployment whose ownership is verified, and resumes exactly that deployment. The engine still re-checks VGW room before creating VPNs.
- **GUI, step 4:** "Connectivity attention required" and "Last deploy run failed" have their own **Resume deployment** button, so an SE without controller access can resume from the browser.
- **Tests:** `tests/test_resume_command.py`.

## Resume after a BGP timeout no longer blocked by the shared-VGW check (2026-12-18, observed live)

- **Symptom:** a deployment in `bgp-attention` showed "Deployment blocked: VPN connections on the shared VGW" in step 3, in place of **Resume deployment**.
- **Cause:** the `doctor` card counted the deployment's own 2 VPNs as used and still asked for 2 more: 8 foreign + 2 own on a 10-slot VGW. The deploy-time guard already excluded the deployment's own VPNs.
- **Fix:** `doctor` passes this workspace's active deployment (`own_active_deployment_id()`, None when there is none or the records are ambiguous). A resume needs no extra slots. A new deployment still needs 2.
- **Bottom bar:** says "Step N needs attention" instead of "Step N complete" when the step is not done. For example, step 3 after a BGP timeout.
- **Tests:** two new cases in `tests/test_traffic_execution.py`.

## Endpoint list path without trailing slash (2026-12-18, observed live)

- **Symptom:** step 2 showed "Infoblox authentication: HTTP 404: API not available at this portal", and deployment was blocked, with a valid admin service API key.
- **Cause:** on `csp.infoblox.com`, `GET /api/universalinfra/v1/endpoints/` returned 404, while `/api/universalinfra/v1/endpoints` returned 200 with the same key. `/api/atcfw/v1/account` and `/api/ddi/v1/ipam/ip_space` also returned 200.
- **Fix:** every endpoint list call now uses `/api/universalinfra/v1/endpoints`. This covers:
  - the readiness probe;
  - `doctor`;
  - the deploy engine's ownership discovery;
  - the step 2 reconciliation.

  Reads by ID keep `/endpoints/<id>`, which has not been retested live.
- **Tests:** `tests/test_csp_paths.py` guards against a trailing slash on list calls. Test fakes updated.

## More DNS zones and DHCP ranges in step 2 (2026-12-16)

- **Step 2** has a card "DNS zones & DHCP ranges" that the SE can edit. It sits below Services.
- **Extra DNS zones:** up to 4, comma-separated (`telemetry_integration.zones.extra`).
  - Each zone is prefixed with the deployment's short ID, for example `<short>.corp.internal`.
  - Each zone gets the two demo records, next to the default `<short>.demo.internal`.
  - Names are checked: at least two labels, not `demo.internal`, no duplicates.
- **Extra DHCP ranges:** up to 4 `start-end` ranges (`telemetry_integration.dhcp.extra_ranges`), at most 254 addresses each.
  - Ranges stay in the deployment's one DHCP scope. That scope is derived from the relay.
  - A range must sit inside the usable part of the scope: AWS reserves .0–.3 and the broadcast address.
  - It must not contain the relay, and must not overlap the default range or another range.
  - Step 2 refuses a range that breaks these rules. Separate DHCP subnets are not offered, because each would need its own relay address.
- **Applying the change:**
  - Saving a change to a DEMO READY deployment starts the mapping job (`demo telemetry -- map`). Step 4 then lists every zone and range.
  - Before READY, the deploy maps them itself.
  - Removing a zone or range does not delete it in the Infoblox Portal.
- **Generated config:** invalid extras in `config.yaml` are left out with a warning and do not stop the run. The parsing and fitting logic is in `backend/src/demo_scope.py`, which now also holds `dhcp_scope()` and `local_ipv4()` (re-exported by `unified_demo`).
- **Tests:** `tests/test_extra_zones_ranges.py` (offline). Not tested against a live tenant.

## 30-day lifetime with one 20-day extension (2026-12-16, preview feedback)

- **Lifetime:** new deployments record `expires_at` = creation + `platform.lifetime_days`, now 30 days (was 10). Existing deployments keep the expiry they recorded. The host expiry report uses 30 for records without one.
- **Extend:** step 4 offers "Extend by 20 days" once per deployment (`platform.extension_days`, default 20; 0 switches it off). The extension counts from the current expiry, or from now if that has passed. `POST /api/expiry/extend` writes it under the engine's deployment lock and refuses while a job runs. It records `extended_at`, `extended_by_days` and `expires_at_before_extension`. The engine keeps a recorded expiry when it resumes.
- **Cleanup** is still manual: a longer lifetime means the VPNs and the NIOS-XaaS service run, and bill, longer.
- **Status cards:** values wrap at spaces instead of mid-word.
- **Tests:** `tests/test_lifetime.py`.

## Access and services in one step; one device-identity mode for SEs (2026-12-16, preview feedback)

- **Five steps:** the access check and the Services form are one step ("Access & services"). The form opens once the deployment checks pass. Later steps are renumbered (Provision 3, Status 4, Traffic 5).
- **SE view:** "Safety rules" (step 3), the DNS "Security demo" profile and the device-identity picker are hidden or removed. Threat Defense has its own tab; administrators keep the picker.
- **Repeat:** every 1, 8, 12 or 24 hours, for 1, 3 or 7 days or until the deployment expires (backend accepts only these).
- **Device identity:** the default stays `edns`, with the device IP and MAC in an EDNS option on queries from the controller. SEs no longer pick a mode; administrators can still set `spoof` under Advanced. Spoof needs the controller's source/destination check off, and step 5 warns when it is configured but the check is on. Whether the portal reports attribute EDNS-tagged queries to the asset is not yet verified live.

## Workspaces on Amazon ECS (2026-12-16, code only)

- **Switch:** `INFOBLOX_DEMO_RUNTIME_BACKEND=ecs` in the portal environment runs each workspace as an ECS-on-EC2 task with awsvpc networking (`backend/src/demo_ecs.py`). Docker stays the default; nothing changes without the setting.
- **Per workspace:** its own task definition family (`infoblox-demo-workspace-<workspace>`) copied from the base definition, with host volumes for `/workspace` and `/registry`. A new revision is registered only on change. Tasks are matched by `startedBy` and the `Workspace` tag, never by name.
- **Access:** the workspace API listens on the task IP, port 8787. The Workspace Manager calls it with the runtime token and `Host: 127.0.0.1:8787`. The token is a RunTask override, not stored in the task definition.
- **Install steps (ECS):** cluster, directory, task definition, task, health, `config.yaml` (written by the task's own `demo setup`). A drifted task is replaced only when no job runs.
- **Template:** `deploy/ecs/infoblox-demo-ecs.yaml` (ECR, cluster, base task definition, roles, task security group, logs, Workspace Manager policy). It does not touch the shared VPC, subnet, route table or VGW. Lint-checked with cfn-lint; not deployed.
- **Switch-over steps:** `docs/ECS_MIGRATION_DESIGN.md`, "Switching a controller to ECS".
- **Tests:** `tests/test_ecs_runtime.py` and `tests/test_ecs_workspaces.py`, against a fake ECS API.
- **End-to-end runbook:** `docs/ECS_E2E_RUNBOOK.md`, with every command for set-up, smoke test, Demo Center run and rollback. It includes the NAT-gateway task subnet that awsvpc tasks need when the shared subnet routes through an internet gateway.
- **Not validated live:** placement, ENI limits per instance type, task-role permissions (Option A or B is undecided), DHCP and DNS from a task IP, and the agent settings. Host volumes restrict this to one container instance.

## SE view simplified; repeating traffic (2026-12-16, preview feedback)

- **Step 2 "Access check" runs by itself.** It runs after step 1 hands the key over, and whenever step 2 opens without
  a result.
  - The key field appears only if the workspace no longer holds the key, for example after a restart.
  - "How validation works" and the per-check list are shown to administrators only.
- **Step 3 "Services"** shows SEs one card: service location, DNS, DHCP, Threat Defense and security policy. AWS,
  VPN, BGP and the traffic defaults are shown to administrators only.
- **Step 4** keeps the progress timeline.
  - SEs get no Edit or Change buttons on the plan or the services.
  - Deploy starts without a confirmation popup. The banner states the usual duration (15 to 25 minutes) and that the
    browser may be closed.
- **Step 5** shows SEs the connection, the DNS zone and DHCP scope, and a short summary (deployment, service IP,
  location, portal, expiry). VPC, VPN and gateway IDs and the cleanup card are shown to administrators only.
- **Step 6:**
  - The "Traffic APIs not fully verified" banner is removed.
  - The tabs are green.
  - Every tab has **Reset to defaults** and **Repeat** ("Run once", or every 15 minutes up to every 4 hours) **for**
    1 hour up to 3 days.
- **Repeating traffic runs in the workspace container**, so it continues with the browser closed.
  - It is managed through `POST /api/schedule`, `POST /api/schedule/stop` and `schedule` in `/api/state`, and saved
    in `state/schedule.json` with no secrets.
  - There is one schedule per workspace.
  - It never overlaps another job, waits while the key is missing or the deployment is not confirmed READY, stops
    when the deployment changes, and never runs past the deployment's expiry.
  - Scheduled runs are always real (no dry run).
- Administrators still see everything (`body.is-admin`). The SE view is a presentation choice, not a security
  boundary.

## Workspace labelled from the API key's account; per-SE workspace inventory (2026-12-16)

- **No customer name to type.** When the API key is validated (`POST /api/credentials`), the workspace reads
  `GET /api/atcfw/v1/account` on its own portal, with no redirects. It keeps only the account name and ID
  (`demo_account.py`, `<workspace>/account.json` with mode 0600, and the registry field `account`), never the response
  body.
  - A 401 refuses the key.
  - A 403, a network error or an unexpected body keeps the key, with a warning that the workspace stays unlabelled.
  - The response shape is not confirmed against a published contract. The parser accepts the object at the top level
    or under `result`/`results`, and the usual name and ID field names. **Validate live.**
- **The label is optional** in the browser installer, `POST /api/workspaces/install` and `install-demo.sh`. The legacy
  `/api/workspaces/open` no longer requires it. An existing workspace keeps its old label until its key is validated.
- **Inventory.** `GET /api/workspaces` adds `account`, `account_label` and `deployments` to each row: the phase,
  service location and expiry of every checkpoint that is not cleaned. No PSKs or resource IDs are included.
  - Rows are filtered as before: the signed-in user's workspaces with Verified Access, otherwise the workspaces whose
    access codes this browser holds.
  - "Your workspaces" now shows one row per POC account.
- **Step 1 is "API key and realm".** `POST /api/workspaces/connect` (Workspace Manager) takes only the key and the
  realm.
  - It reads the account, and the workspace name defaults to it (e.g. `acme-bank-4f2a9c`; the name field is optional).
  - A workspace that is already running is reopened with the new key, using an access code the browser holds.
  - Otherwise it is installed or restarted, and an extra installer step hands the key to the container after
    `demo setup`.
  - The key waits only in the Workspace Manager's memory (`_pending_keys`) and is dropped when the install ends,
    whatever the result. It never appears in the job, log or registry.
  - A 401 is reported against the selected realm. If the account cannot be read for any other reason, the SE must
    enter a workspace name.
- **Moving to ECS:** proposed in `docs/ECS_MIGRATION_DESIGN.md`, with ECS on EC2 recommended. EKS was considered and
  not chosen. Nothing is implemented or created yet.

## Synthetic DHCP: strict DORA results, portal lease check, earlier IP space, API key check

Validated by hand on the controller on 2026-12-14 before these changes: one synthetic client completed DORA
through `dras` from the workspace container (D1 O1 R1 A1, lease 10.10.1.200 from 10.20.9.3, relay
10.10.1.123) and the lease appeared in the Portal a few minutes later. The changes below are tested offline
only (fake DHCP server, fake DDI API, recorded dras output).

- **Strict success.** A dras request succeeds only with an ACK in its counters and a leased address in its
  lease file; exit code 0 alone, or "ACK without a lease line", is no longer a success.
- **Per-client outcome** (`dora-complete`, `no-offer`, `offer-no-ack`, `nak`, `failed`) and **totals**
  (clients, DISCOVER, OFFER, REQUEST, ACK, NAK, leases, failed) in `demo dhcp synthetic` and in the
  `demo traffic` DHCP stage detail shown by the Demo Center.
- **Portal lease check.** Each leased address is looked up in `dhcp/lease` by address (filter) for up to
  `dhcp.lease_check_seconds` (default 180 s); the record must mention the client's MAC. Reported as
  confirmed, not visible yet, or check unavailable; never fatal, leases are not released.
- **Checks before sending:** dras present with file capabilities, UDP 67 free on the host, relay is a local
  address. `dhcp.provider: dra` without dras is an error instead of a silent switch; the native fallback is
  announced.
- **Hostnames** are `dhcp-<short deployment id>-NNNN` (`dhcp.hostname_prefix`).
- **Earlier IP space.** Older releases named the deployment's IP space `demo-<ID>` (`demo-demo-...`) and the
  DHCP host stays tied to it; `ipam.legacy_ip_spaces` lists that name and it is used when it exists with the
  managed tag. The API's "assigned to ip_space" 400 is explained and nothing is changed.
- **API key check** (`demo_apikey.py`, used by the DDI, Asset Insights, TIDE and CSP clients and the GUI):
  surrounding whitespace removed, control characters refused by position, a hint on 401/5xx when the key is
  not 64 hex characters. A badly pasted key had made every endpoint answer HTTP 500.
- **401 vs 403.** The "needs a DDI role" text now appears only on 403; a 401 says the key was not accepted.

Migration: run `demo configure-telemetry` (or any deploy/traffic run) to regenerate `telemetry.config.yaml`
with `hostname_prefix`, `lease_check_seconds` and `legacy_ip_spaces`. An `apply` from an older release may
have created an empty, tagged IP space named after the deployment ID; it is harmless and left in place.

## Administrator view, and simpler steps 2 and 3 for SEs

- **SEs see less.**
  - Step 2 shows only its four summary rows. A failing check still shows its card inside its row.
  - The per-check list ("Show all N checks") and the passed count are for administrators only.
  - Step 3's "Traffic & telemetry" card (default device identity, TIDE domains to fetch, maximum devices) moved under **Advanced**. The defaults are unchanged: EDNS, 100, 500.
- **Step 2 warnings give the real reason.** The TIDE and Asset Insights rows are worded from the probe's result: HTTP 403 (access denied for this key), 404 (not at this realm's portal), 5xx or a timeout (access may be fine; the traffic run retries).
- **Administrator view.** The Workspace Manager decides for each request who is an administrator:
  - **With Infoblox SSO (Verified Access):** the signed-in email is in `INFOBLOX_DEMO_SSO_ADMINS`. A code is never accepted instead.
  - **Localhost/SSM mode:** the controller's administrator code, issued with `demo-workspace admin-code` (shown once; `--remove` turns it off). Only its salted hash is stored, in `admin-code.json` beside the workspace registry (mode 0600). In the GUI, select **Administrator** at the bottom of the left rail and enter it. It is kept for that browser tab only.
  - The administrator view shows every readiness check and allows changes to administrator-managed parameters (AWS, VPN and DHCP overrides). It never opens another SE's workspace in local mode.
  - The portal forwards the decision to the workspace container as `X-Infoblox-Demo-Admin`. The container trusts it only on a request that also carries its runtime token, so a browser cannot set it. `INFOBLOX_DEMO_ADMIN_EDIT=1` still turns the administrator view on for a whole container, for example for `demo web` without the portal.
  - Limits: the administrator code is only as strong as keeping it private. Anyone with Docker or root access on the controller can still read every workspace.
- **Live console:** when it is open, the page gets room at the bottom, so the "Continue to step N" bar is not hidden behind it.
- **Tests:** 544 offline, including `tests/test_admin_view.py`. Not validated against a live Verified Access instance.

## DNS zone and DHCP scope mapped per deployment, and a shorter step 2

- **Each deployment gets its own DNS zone.** It is named `<short id>.<configured zone>`, for example `3b1f8e.demo.internal`, and served only by that deployment's NIOS-XaaS DNS host.
  - Previously every deployment in a tenant used `demo.internal`, and each run added its own DNS host to that one shared zone.
  - Records are unchanged: `host1` A `10.99.0.10` and `host2` A `10.99.0.11`.
  - The normal DNS profile queries the deployment's own names.
- **The DHCP scope is derived from the relay.** The DHCP server answers only for a subnet that contains the relay address (giaddr), which is this controller.
  - The scope is therefore the shared client subnet when the relay is in it (otherwise the relay's /24), with a 21-address range near the top (`.200` to `.220` in a /24) that never includes the relay.
  - It lives in the deployment's own IP space on its own DHCP host, so deployments never collide.
  - An administrator scope in `config.yaml` is used only when it contains the relay.
  - The scope and relay fields moved from step 3 to the administrator-only "Advanced" section.
- **New `demo map` command** (`map` action in the web API) creates or confirms both mappings, then checks them:
  - the zone's names must answer authoritatively from the service IP;
  - the subnet and range must exist on the DHCP host.
  - It records the outcome in `state/mapping.json`. Exit 3 when either needs attention.
- **After DEMO READY** the Demo Center runs `map` automatically, then collects devices and threat domains.
- **Step 5 has a "DNS and DHCP on this deployment" section** with two cards and a Check mapping button:
  - **DNS zone:** the zone, its records, the DNS host it is served by, and how many names answer.
  - **DHCP scope:** the IP space, subnet, range, DHCP host and relay.
- **`demo dns run` (the DNS tab) confirms the zone first**, as the DHCP tab already does for its network (`--no-ensure-zone` skips it).
- **Step 2 shows four plain-language rows** instead of 23 cards: Infoblox key, portal and controller; NIOS-XaaS, DNS, DHCP and Threat Defense; AWS shared network and VPN room; demo traffic.
  - Each row reads Ready, "Works, with a limit" or "Fix needed".
  - A failed check opens under its row.
  - Checks that can never be verified (licensing, unreadable quotas) no longer raise a warning.
  - Every check is still one click away for the administrator.
- **Migration:** the next `map`, DHCP or DNS run creates the new zone and scope. Objects created under the old names are left as they are: the shared `demo.internal` zone, an IP space named `demo-demo-…`, and a `10.40.0.0/24` subnet. Remove them in the Infoblox Portal once no deployment uses them.
- **Tests:** offline, `tests/test_mapping.py` (14). Not tested live: zone propagation time and authoritative answers from NIOS-XaaS, and DORA with the derived scope (checklist T3, T5).

## Guided step order, live traffic progress, and DHCP that sets up its own network

- **Each step opens only after the one before it succeeded.**
  - Locked steps are greyed out in the rail and say what opens them.
  - Steps 1, 2, 4 and 5 end with a "Continue to step N" bar.
  - A workspace with an existing deployment keeps steps 3 to 5 open once the key is validated, even if a check that only matters for a new deployment fails (for example a full shared VGW), so it can still be resumed.
  - A stopped deployment shows Resume in step 4, and step 6 stays locked until it is DEMO READY.
- **Full demo tab.** The Generate demo traffic button is at the top of the card. While it runs, each stage shows Running, Done, Warning, Skipped or Failed, with a progress bar and the current stage name. When it ends, a banner summarises DNS, Threat Defense and DHCP. Stages come from the run's own output (`== N. stage` and its result line), returned as `job.stages` by the workspace API (`demo_web.app.traffic_stages`).
- **DNS, Threat Defense and DHCP tabs** show a progress card while their run is going (time left for DNS and Threat Defense, from the chosen duration), then a completed or stopped banner with the figures.
- **Device identity** (how a query is attributed to a device: EDNS tag, device IP or controller) moved under "Advanced" in the DNS and Threat Defense tabs. The deployment's configured default (EDNS) applies unless changed.
- **The DHCP tab now creates the DHCP network first.** `demo dhcp synthetic` creates or confirms this deployment's IP space, subnet and range, assigned to its NIOS-XaaS DHCP host, and waits for the configuration to reach the server. This is idempotent and matches the full demo's "DHCP network" stage. Previously the tab sent DORA without any network, so the server never answered. Use `--no-ensure-network` to skip the setup.
- **A relay address outside the scope is refused before sending.** The DHCP server answers only for a subnet that contains the relay address (giaddr). If none of the demo subnets contains it, the DHCP tab and the full demo's DHCP stage now stop with the reason instead of reporting five "no replies".
  - With the default scope `10.40.0.0/24` and the controller as relay (`10.10.1.123`), this check fails.
  - Fix it in step 3 by setting the DHCP demo scope to a subnet that contains the relay. Its range must avoid addresses in use.
- **IP space name:** `demo-<deployment id>` produced `demo-demo-…` because deployment IDs already start with `demo-`. The IP space is now named exactly after the deployment ID. An IP space already created under the old name is not renamed or removed.
- **Tests:** offline, including `tests/test_traffic_stages.py`, `tests/test_ip_space_name.py`, and the new DHCP network cases in `tests/test_ipam.py`. Not tested live: DORA against NIOS-XaaS with a scope that contains the relay (checklist T3).

## One command for demo traffic, and a simpler Demo Center

- **`demo traffic` is the one command.** It runs these stages in order: deployment readiness, Asset Insights discovery, TIDE (fetched when no snapshot exists), asset correlation, demo zone and DHCP network, DNS, Threat Defense, synthetic DHCP, then the verification checklist and summary. `demo discover` and `demo prepare` stay for troubleshooting.
- **Zero eligible devices is not an error.** The run prints `Assets discovered: 0`, marks correlation, DNS and Threat Defense as SKIPPED with the reason, and still runs synthetic DHCP. The result is `COMPLETED WITH SKIPPED MODULES`.
- **A failed discovery is FAILED, not zero assets** (401, 403 and timeouts included). It never falls back to an older inventory: DNS and Threat Defense are skipped and DHCP still runs. The result is `COMPLETED WITH FAILURES`.
- **Each run starts from a fresh inventory.** A successful discovery replaces the stored inventory, so devices from another deployment, tenant or realm are never reused.
- **Failures stay contained.** A DNS or Threat Defense failure no longer prevents synthetic DHCP, which now runs after them.
- **Clearer output.** Step marks are ✓, ⚠, ✗ and SKIPPED, with counts for discovered, eligible and excluded devices. Each run ends with a `Result:` line, and the summary report records `result` and the discovery outcome.
- **Demo Center:**
  - The rail has six steps. The separate Discover devices and Enable services steps are gone.
  - Devices and threat domains are collected automatically once the deployment is ready, with a notification of the counts.
  - Services are shown as a status card under Provision NIOS-XaaS, because they are chosen in step 3 and switched on by the deploy.
  - Generate traffic opens on **Generate demo traffic**, the same workflow as `demo traffic`. It shows the last run's per-module result, and devices and TIDE as a collapsible card.
  - The step rail is on the right.
- **Tests:** `tests/test_unified_traffic.py` (9) covers multiple, one, zero and no eligible devices; 401, 403 and timeout; no stale inventory; repeated runs; DNS or Threat Defense failure with DHCP continuing; and DHCP failure.

## Administrator-managed shared network, IAM examples and repository hygiene

- **SE deploys never create shared AWS infrastructure.** `demo deploy` refuses when the shared VPC, subnet, route table or VGW is missing, instead of creating them. An administrator creates them once with `INFOBLOX_DEMO_ADMIN_BOOTSTRAP=1`, which keeps the previous behaviour for that run.
- **IAM examples** (`docs/iam/`):
  - The controller role no longer includes shared-network creation; it moved to `admin-bootstrap-policy.example.json`.
  - Deletes, terminate and start are limited to resources tagged `ManagedBy=Infoblox-Sales-Demo`.
  - `servicequotas:ListServiceQuotas` is listed as optional.
  - The demo-client example is now a valid policy; an empty statement list is rejected by IAM.
  - These are examples: compare them with the deployed roles.
- **CI:**
  - Runs `pytest` over all tests (unittest discovery skipped the pytest-style ones) and `bash -n` on the installer.
  - Lints `backend` and `tests` (the old path didn't exist).
  - Adds an advisory `pip-audit`. Internal packages that pip-audit cannot resolve are reported as not audited, not as vulnerability-free.
- **Repository:**
  - `.scannerwork/` and the generated egg-info are no longer tracked; `.gitignore` covers them, plus logs, keys, `allocations.db` and `expiry-report.json`.
  - The four helper scripts are now executable in Git.
- **Tests:** `tests/test_admin_network.py` (3).

## Ten-day lifetime, expiry report and deployment docs (architecture review, batch 8)

Addresses blocker B11 as far as is safe without live validation. Automatic deletion stays disabled.

- **Recorded lifetime:** real deployments record `expires_at` = creation + `platform.lifetime_days` (default 10, administrator-managed). Older records use `created_at` + 10 days.
- **Host expiry report:** `backend/src/demo_expiry.py` uses the standard library only.
  - A systemd timer runs it hourly (`deploy/systemd/`), independent of SE sessions and containers.
  - It classifies every deployment that still owns cloud resources (active, due-soon, expired, unknown-expiry, unreadable) and writes `<shared>/expiry-report.json`.
  - It deletes nothing.
- **Visible to SEs:** `demo status` and the Demo Center show the expiry date and the host scan result. An expired deployment shows "Past its lifetime: cleanup due".
- **Documentation:**
  - `docs/DEPLOYMENT.md`: controller upgrade and migration steps.
  - `docs/EXPIRY_AND_CLEANUP.md`: what must be true before unattended cleanup is enabled, including the service-credential design (a tenant-scoped key in a secret store, never a personal key).
  - `docs/LIVE_VALIDATION_CHECKLIST.md`: read-only and approved live checks.
  - README and CLAUDE.md updated.
- **Installer fix:** batch 6 left a literal `
` in the `docker run` continuation, so Docker read `n` as the image name, while `bash -n` still passed. It is fixed, and `tests/test_installer.py` now runs the installer with a recording `docker` stub and checks the exact `docker run` arguments.
- **Tests:** `tests/test_expiry.py` (4) and `tests/test_installer.py` (1). Full offline suite: 450 passed.
- **Checked end to end in WSL:** the real installer (realm Stage) created a container with `/workspace` and `/registry`, the Stage location and structured readiness. The host expiry scan flagged a seeded expired record, and `demo status` showed its expiry. No cloud calls were made.

## Workspace access codes and container runtime tokens (architecture review, batch 7)

Fixes blocker B3: any user on the controller, or anyone with a port forward, could list, open and drive any SE's workspace through the Workspace Manager or the container's own port.

- **Access code per workspace.** Creating a workspace issues a random access code, shown once to its creator with a Copy button and kept only in that browser.
  - The Workspace Manager stores only a salted PBKDF2 hash.
  - Every workspace route (state, config, insights, credentials, readiness, run actions, install progress) needs the code: 401 without it.
  - Re-installing or reopening an existing name needs its code: 403 without it.
- **Workspace list:** shows only the workspaces whose codes this browser holds; other SEs' workspaces are not listed. Step 1 has an "Open with access code" form for another browser or computer.
- **Legacy workspaces** created before access codes stay locked until an administrator issues a code with `demo-workspace issue-code NAME`, so nobody can claim one first. The same command rotates a lost code.
- **Runtime token per container.** The Workspace Manager gives each container a secret token, which it alone holds in its 0600 registry, and sends it on every proxied call. The container's API refuses any `/api/` call without it (401), so the per-SE loopback port can't be used to bypass the access code.
- **No secrets in output:** listings, install views and the admin CLI never show the code hash, salt or runtime token.
- **Limit:** this separates SEs from each other at the application level. Anyone in the host's `docker` group or with root (including the shared `ssm-user`) can still inspect containers and their environment. Separating that needs separate host accounts or controllers. Installer-made runtimes, used directly through `demo web start` and SSM forwarding, remain single-user.
- **Tests:** `tests/test_access_codes.py` (8).
- **Checked in WSL:** a workspace container refused direct API calls without, or with a wrong, runtime token (401), and accepted the Workspace Manager's. The preview shows the one-time access-code dialog.

## Shared reservation registry across runtimes and realms (architecture review, batch 6)

Fixes blocker B9: two runtimes, in any realm, could choose the same service /24 or tunnel /30 before the first one's customer gateways existed in AWS.

- **Registry** (`backend/src/demo_allocator.py`): one SQLite database on the controller, `/var/lib/infoblox-nios-xaas-demo-shared/allocations.db` (override with `INFOBLOX_DEMO_SHARED_DIR`).
  - Every runtime container mounts it at `/registry`, whether made by the installer or the Workspace Manager.
  - A deployment reserves its service network and both tunnel CIDRs in one `BEGIN IMMEDIATE` transaction, skipping live reservations of every realm and anything AWS already shows.
- **Leases:** a dry-run plan's reservation is a 24-hour lease. A real deployment's reservation never expires; it is released only when cleanup verifies the resources are gone.
- **Held networks:** a saved plan or checkpoint whose network is held by another deployment is refused before any Infoblox or AWS change.
- **Unique MAC prefix per runtime:** the registry also allocates one synthetic-DHCP MAC prefix per runtime, unique on the controller. The Workspace Manager, the DHCP commands and the GUI all use it.
- **Host-wide DHCP lock:** synthetic DHCP sends (`demo dhcp synthetic` and the full demo) take a lock, because every runtime shares the host network and UDP 67. A second runtime waits up to two minutes, then gets a clear message.
- **No registry mounted** (older containers, or bare CLI use): the engine warns and keeps the previous AWS-plus-local check. The Workspace Manager reports a missing mount as drift and recreates the container when it is idle.
- **Installer:** bootstraps the shared directory (0700, with sudo only if it is missing) and mounts it.
- **Tests:** `tests/test_allocator.py` (12), including 16 concurrent reservations from 8 processes with no overlap, and the engine refusing a plan whose network another runtime holds.
- **Checked in WSL:** two separate containers reserving at the same time through one registry made 40 reservations with no overlap, and each got its own MAC prefix.
- **Migration:** recreate existing runtimes with the current installer or Workspace Manager, so they mount `/registry`. Their recorded networks are respected through the AWS check until they are recreated.

## Traffic correctness (architecture review, batch 5)

Fixes blocker B10: the demo traffic told the wrong story.

- **Normal DNS no longer queries threat domains.** The generated config used the TIDE threat snapshot as the domain file for normal traffic. Normal DNS now uses `telemetry_integration.normal_domains` (default: reserved `example.com` names) plus the demo zone's own records, such as `host1.demo.internal`, which NIOS-XaaS answers authoritatively.
- **suspicious-domain works.** TIDE domains whose class is in `threat_defense.tide.suspicious_classes` (default `Suspicious`, case-insensitive) join the `suspicious` scenario set; the rest stay `blocked`. The class names are not verified against every tenant, so the list is configurable.
- **Scenarios offered match the config.**
  - `high-volume-dns` is no longer offered: the generated config disables it for safety, so it was always refused.
  - The GUI disables `blocked-domain` or `suspicious-domain` when the TIDE snapshot has no domains for it.
  - The TIDE view groups domains by their TIDE class, not by the internal scenario set.
- **Full-demo DHCP uses synthetic clients.** It used Asset Insights devices' MACs. It now uses five generated clients with this runtime's MAC prefix, the same rule as `demo dhcp synthetic`.
- **One MAC prefix rule.** `demo dhcp synthetic` now defaults to the prefix the Workspace Manager assigned (`INFOBLOX_DEMO_DHCP_MAC_PREFIX`), which is also what the GUI shows. Before, the CLI ignored it.
- **DORA counts.** Every DHCP result records Discover and Request sent, and Offer and ACK or NAK received. The counts come from the built-in client step by step, and from `dras`'s own counters. The GUI shows them per client, plus a "Recent DORA" summary.
- **Tests:** `tests/test_traffic_correctness.py` (12); the full-demo test now expects synthetic DHCP clients.

## Honest readiness, stored service location and UNKNOWN REALM (architecture review, batch 4, part 2)

Fixes blocker B8 and the service-location and legacy-realm gaps.

- **PASS, FAIL or UNVERIFIED.** Every readiness check now has a state: `pass`, `fail`, `unverified` (could not be checked) or `skipped` (not applicable). Only a FAIL blocks deployment; UNVERIFIED is shown, but does not block.
  - **HTTP codes:** 401 means a rejected key. 403 means access denied, which is not proof of a missing licence: it is a FAIL where the API is needed to deploy, otherwise UNVERIFIED. 404, 5xx and network errors are UNVERIFIED.
- **No fake licence check.** The old "NIOS-XaaS" card repeated the authentication request. It is replaced by:
  - "NIOS-XaaS API access", from the same request, which never claims a licence;
  - "Licences and entitlements", always UNVERIFIED, because no verified licensing API is used.
- **Separate transport checks:** portal DNS resolution, and HTTPS with TLS certificate verification (no API key sent), alongside authentication.
- **Disabled services don't block.** DNS and DHCP/IPAM API checks are skipped when the service is off, and they now count as traffic prerequisites. The Threat Defense policy check runs only when Threat Defense is on.
- **Controller capacity:** at least 0.5 GiB disk free for the workspace, and at least 0.25 GiB memory available.
- **AWS checks, one card each** (`demo readiness` / `doctor`; read-only apart from EC2 DryRun):
  - AWS identity;
  - the shared VPC, subnet and route table: FAIL if missing, because the administrator manages them;
  - the shared VGW attached to the VPC;
  - free service networks and tunnel pairs, across all realms;
  - EC2 permissions, by dry-running CreateCustomerGateway and CreateSecurityGroup;
  - VPN and customer-gateway quotas versus use, which is UNVERIFIED without `servicequotas:ListServiceQuotas`.
  - `doctor` prints one line per check and a final `DOCTOR-JSON` line, which the Demo Center turns into cards. It exits 1 when any check fails, and no longer stops with an error when the API key is missing.
- **Service location stored and locked.** New plans and checkpoints record `service_location`. Deploy and resume refuse when config.yaml names a different location, and a new deployment must use a location from the realm's administrator list.
- **UNKNOWN REALM.** A checkpoint or saved plan without `portal_url` is no longer assumed to be US: every action is refused until the realm is verified.
  - `demo migrate-realm --deployment-id ID` records the workspace's portal only when that portal lists the deployment's own NIOS-XaaS endpoint, or when no CSP resource was ever created.
  - The Demo Center shows the record's realm as unknown and refuses a legacy plan.
  - **Migration:** run `demo migrate-realm` once for each legacy record, in a workspace pinned to the realm that record belongs to.
- **GUI:** step 2 shows Pass, Fail, Unverified and Skipped on every card, with counts such as "14 / 16 · 2 unverified". The deploy gate lists only failed checks.
- **Tests:** `tests/test_readiness_honest.py` (15), plus the updated legacy-realm tests. Full offline suite: 414 passed.
- **Checked in a container:** `demo setup` for a Stage runtime writes the Stage location, and `demo readiness` reports a missing key and credentials as separate failed checks.

## Deployment parameters: administrator-managed AWS values and per-realm service locations (architecture review, batch 4, part 1)

- **AWS-side values are read-only for the SE.** These are fixed by the shared AWS environment, so changing them in the GUI could only break the deployment:
  - the AWS region, the shared VPC and client-subnet CIDRs, the service-network pool and prefix, and the demo client instance type;
  - both ASNs. The VGW's ASN is set when the VGW is created, so a new value in config would only cause a BGP mismatch.
  - The GUI shows them, labelled "Managed by the controller administrator". The backend refuses changes unless `INFOBLOX_DEMO_ADMIN_EDIT=1` is set for that workspace.
- **Service locations per realm** (`config/service_locations.yaml`, `backend/src/demo_locations.py`):
  - The realm and the NIOS-XaaS service location are independent. No verified catalogue API exists, and the Infoblox documentation points to status.infoblox.com instead of a fixed list, so the allowed names come from an administrator-maintained file, seeded only with observed values.
  - Seeded values: US `AWS Europe (Frankfurt)` (used by live deployments); Stage `AWS US East (N. Virginia)` (Stage refused Frankfurt; the exact portal name still needs confirming). EU and Sydney are empty until names are confirmed.
  - A realm with a list accepts only those names, shown as a dropdown. A realm without one accepts typed names, flagged as unvalidated.
  - New configs (from `demo setup` or the GUI) take the realm's first listed location, never Frankfurt for every realm.
- **Footprint stays locked until fully cleaned.** Location, realm and the other footprint values used to unlock at `aws-cleaned`, while the NIOS-XaaS service could still exist. They now stay locked until `cleaned`.
- **Fresh GUI config for a pinned runtime** now writes the pinned realm and portal URL, as `demo setup` does. Before, it wrote only the template's US default.
- **Tests:** `tests/test_parameters_admin.py` (10). Full offline suite: 399 passed. Step 3 rendered headless: administrator-managed fields read-only, location dropdown, no script errors.

## CSP and AWS reconciliation safety (architecture review, batch 3)

Fixes blockers B6 and B7, plus the client and VPN reuse defects.

- **Paged CSP listing** (`CSP.list_all`): endpoint and access-location lists are read with `_limit`/`_offset` (page size 1000). A list counts as complete only when the last page is short and no page repeats.
  - When the deployment's endpoint is absent and the list can't be proven complete, deploy refuses instead of creating a second universal service.
  - If the API rejects the paging parameters (HTTP 400), discovery falls back to the previous single GET with a warning.
  - Cleanup's "verified absent" (`strict=True`) needs a list proven complete by paging, so neither the fallback nor a single-object `result` response can record a service as gone.
  - **Unverified:** whether the `universalinfra` APIs honour `_limit`/`_offset`; this needs a read-only check against a Stage tenant.
- **CREATE recorded immediately.** `csp_create_posted_at`, and the endpoint ID when already listed, are checkpointed right after the CREATE POST, before the provisioning wait of up to 15 minutes. A run interrupted in that window now resumes as "created", waiting for the service or refusing to recreate it, and never POSTs again.
- **UPDATE keeps ownership.** The universal service keeps its `managed-by` and `deployment-id` tags (previously sent as `{}`) plus any other tags it had. The endpoint keeps its tags. The service keeps its current name when the API reports it, so it is never renamed silently.
- **Retry-safe demo client.**
  - The security group is reused when it already exists for this deployment, and is created with its tags in the same call. A same-named group that isn't ours blocks.
  - A stopped or stopping client of this deployment is started, not duplicated. Two tagged clients block.
  - The example controller IAM policy now lists `ec2:StartInstances`. The deployed role needs it too.
- **CIDR check on every VPN reuse path.** The customer-gateway/VGW fallback lookup and the `InvalidCidr.InUse` rediscovery now apply the same CGW, VGW and inside-CIDR verification as the primary path.
- **No reviving cleaned deployments.** A leftover saved plan whose deployment is `cleaned` or `aws-cleaned` is refused. A dry run of an existing deployment no longer writes a saved plan.
- **Tests:** `CspSafety` (6) and `AwsReconcile` (6) in `tests/test_deployment_lifecycle.py`. Full offline suite: 389 passed. Image rebuilt and smoke-tested.

## Status truth (architecture review, batch 2)

Fixes blocker B5: the GUI could show "Demo ready" for a deployment that wasn't working.

- **READY is now gated on end-to-end checks in the engine.** After every selected tunnel is UP with routes, `_verify_connectivity` also checks:
  - **VPC routes:** every shared route table propagates from the VGW and has an active route to the service IP through it (`AWS.service_routes`, retried for about two minutes because propagated routes can lag).
  - **DNS:** the service IP answers a DNS query sent from the controller (`service_dns_check`). Any reply counts, including NOERROR, NXDOMAIN or REFUSED.
  - Each result is saved in the checkpoint as `service_checks`.
  - If either check fails, the deployment stays resumable with exit 3 and a specific `last_error`, never READY. The phase key stays `bgp-attention` for compatibility; it is labelled "connectivity attention".
- **Partial reconciliation is never READY.**
  - **Before:** reconciliation marked a deployment `partial` when only the AWS side or only the CSP side was found, and still flagged it verified. The GUI then showed "Demo ready" from the saved phase.
  - **Now:** the backend computes `ready_verified`, true only when the checkpoint is `ready` and either this session's own deploy job just wrote it, or the last live reconciliation found both sides. Where tunnels are recorded, the live AWS view must also show every selected tunnel UP with routes.
  - A reconciliation of a different deployment record doesn't count.
- **Live tunnel view.** Reconciliation reads each selected tunnel's live AWS status, matched by outside IP. VPN connections in state `deleted` no longer count as found.
- **Traffic gate:** services and traffic actions are refused (409) until READY is confirmed.
- **GUI:**
  - "Recorded as ready, not confirmed live", with the live reason (for example, "16.0.0.2 DOWN, 0 routes").
  - A failed deploy run is shown as failed at its stage, not just "Resumable".
  - Status facts show where the status came from: this session's deploy run, a live AWS and Infoblox check with its age, or the saved checkpoint only. They also show the engine's saved checks.
  - Tunnels show the live AWS view when one is available.
  - The top pill reads "Not confirmed live", "Connectivity attention" or "Deploy failed · resumable".
- **Tests:**
  - `tests/test_status_truth.py` (8): what may be called READY, live tunnel matching, the traffic gate.
  - `ReadyGate` in `tests/test_deployment_lifecycle.py` (6): routes, DNS with a local responder, and READY only when BGP, routes and DNS pass.
  - Full offline suite: 377 passed. The real UI was rendered headless for the confirmed, unconfirmed and failed states with no script errors.
- **Not verified live:** the route and DNS checks have not run against a real VGW or NIOS-XaaS service.

## Isolation between SE runtimes (architecture review, batch 1)

Fixes blockers B1, B2 and B4 from `docs/ARCHITECTURE_ALIGNMENT_v1.3.0.md`.

- **Unique workspace ports.** Ports were `sha256(name) % 1000` with no uniqueness check, and the portal never confirmed which container answered. Two colliding workspaces could send one SE's API key and deploy requests to another SE's runtime. Now:
  - A new workspace takes the first free port at or after its hash, under a registry file lock. Ports held by other workspaces or already bound are skipped.
  - Existing workspaces keep their port. The registry refuses a duplicate port, and is written atomically.
- **Runtime identity on every portal call.** The Workspace Manager names the runtime it expects (`X-Infoblox-Demo-Runtime`). A container answering for a different runtime refuses with 409.
  - `/api/health` reports `runtime_id`, and the portal's health check refuses a mismatch.
  - The running-job check treats a mismatch as busy, so the wrong container is never recreated.
- **CSRF and DNS-rebinding guard on both web servers** (`backend/src/web_guard.py`):
  - Every POST needs the `X-Infoblox-Demo` header (a foreign page can't send it without a CORS preflight, which these servers never answer) and a JSON body.
  - `Host` must be a loopback name; any port is accepted, because SSM forwarding may use a different local port.
  - A cross-origin `Origin` is refused.
  - Before this, any web page open in the SE's browser could POST a deploy to `127.0.0.1`. This is still not authentication: per-SE authentication needs the broker (batch 7).
- **No container recreate while a job runs.** Changing the customer label used to run `docker rm -f` even mid-deployment. It is now deferred while a job is running, in both the installer job and `create()`.
- **One image.** The Workspace Manager defaulted to `infoblox-nios-xaas-demo:2.2.0`. It now uses `infoblox-nios-xaas-demo-backend-mvp:1.3.0`, like `install-demo.sh`, and a test keeps them in step.
- **Tests:** `tests/test_web_guard.py` (14 tests). Full offline suite: 363 passed.
- **Checked in WSL with real containers** (no API key, no cloud calls):
  - Two portal workspaces in a two-port range got distinct ports and verified identities.
  - A cross-site `text/plain` POST, a rebinding `Host` and a foreign `Origin` were refused (403).
  - A portal call naming the wrong runtime was refused (409).
  - The real UI, run headless, still loads with no script errors.

## Fixed after the Docker test

- **`demo web` never reached the web server.** The launcher defined the browser-UI commands but never routed `web` to them; this dates back to the first MVP commit. `demo web start` therefore failed with "invalid choice: 'web'", and portal-created containers (command `demo web foreground`) could not start. It is now routed, the help text lists it, and a regression test covers it.
- **Unverified deployment record shown as missing.** Steps 5, 6 and 8 said "No active deployment" or "Finish provisioning" when a local checkpoint existed but readiness had not reconciled it. They now say the record is not yet verified and point to step 2. The step 7 data summary now shows the same inventory and TIDE counts as step 6 instead of "—".
- **Portal containers briefly reported an invalid portal.** Before `demo setup` writes `config.yaml`, `/api/health` compared the pinned realm with the template's US default. A pinned runtime now reports its own portal from the start.

## Raw-socket and DHCP traffic in containers: capability-scoped helpers

**The problem, found in the Docker test:** Docker's `--cap-add NET_RAW` only adds the capability to the bounding set. A non-root process (`--user uid:gid`) gets **no effective capabilities** (`CapEff=0`). Inside a runtime, raw sockets (DNS `spoof` mode, the default) and binding UDP 67 (DHCP relay) therefore failed.

**The fix:** the backend stays a non-root process with no capabilities. Two small binaries in the image carry file capabilities, and the container's bounding set now allows them (`--cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE`, in both the installer and portal containers):

| Helper | File capability | Used for | Restrictions |
|---|---|---|---|
| `dras` (vendored Infoblox DHCP Relay Agent Simulator) | `cap_net_bind_service,cap_net_raw` | DHCP DORA, binding UDP 67 | Patched to run as non-root only when it holds the capability its mode needs |
| `ibdemo-dnssend` (new, `helpers/ibdemo-dnssend/`) | `cap_net_raw` | DNS `spoof` mode | See below |

`ibdemo-dnssend` is deliberately narrow:
- It opens one raw socket, then **drops all capabilities and sets no-new-privileges** before reading any input.
- It builds each query itself from (source IP, query type, name). Callers cannot supply raw bytes, ports or protocols.
- It sends only to UDP 53, and only between private IPv4 addresses (10/8, 172.16/12, 192.168/16, 100.64/10).
- It has a hard ceiling of 1,000 packets/s, above Python's 200 qps safety limit.

**Python wiring:**
- `SpoofResolver` uses the helper, keeping one process per run, and falls back to scapy only when the helper is not installed (for example, on a host run as root).
- DHCP uses `dras` when installed: the unified config now sets `provider: auto` with `use_sudo: false`, and `demo dhcp synthetic` prefers `dras`. The built-in relay client remains the fallback.
- The Python `dras` provider's renew command is fixed (`-w` takes no value in the vendored source), and a "no replies" result is now reported as such rather than as exit code 1.

**Readiness:** step 2 gains a **Traffic helpers** check (traffic scope). It decodes `dras`'s file capability, checks the container's bounding set, and starts the DNS helper until READY. No packets are sent.

**Build:** a build stage compiles both helpers, so the runtime image has no compiler. `dras` also needed an include fix to build against Linux 5.2+ headers (`SIOCGSTAMP`). The image is 332 MB.

**Tested end to end in WSL**, on a throwaway dummy interface (no packet left the VM), inside a real non-root runtime:
- The backend process had `CapEff=0`.
- Spoofed queries were captured on the wire with `tcpdump` (`10.40.0.150 > 10.99.99.53.53: A? www.example.com`, plus TXT and AAAA via the Python resolver). A public source address was refused.
- After READY the helper showed `CapPrm=0 CapEff=0 NoNewPrivs=1`.
- `dras` completed a full DORA against a fake DHCP server on UDP 67, and the Python `dras` provider obtained 2/2 leases.

**Not tested:** these helpers on the Amazon Linux controller, or against a real NIOS-XaaS DHCP/DNS service.

## Outstanding (unchanged)

- Automatic ten-day cleanup: needs a scheduler and authorized durable credentials.
- CSP deletion contract and AWS ownership verification, live.
- BGP/NHT root cause.
- Central atomic network allocation across runtimes and realms. A new deployment's /24 becomes visible to other runtimes only when its customer gateways are tagged in AWS, after the NIOS-XaaS service is provisioned (up to about 15 minutes). Two runtimes, in any realm, that allocate in that window can choose the same /24. Avoiding that needs a shared transactional registry (SQLite on one controller, or DynamoDB conditional writes across controllers).
- API-key-to-tenant binding and complete entitlement checks.
- Strong user isolation: the shared SSM user, Docker and the instance role.
- Live testing in all four realms.

## Migration

- Existing runtimes and portal workspaces are not upgraded by building a new image. Preserve their workspaces and create new runtimes for 1.3.0.
- Existing configs whose `base_url` is one of the four portals keep working. Any other value is now rejected; set the realm in step 3 (or `infoblox.realm`) instead.
- Existing checkpoints without `portal_url` are treated as US. Resuming them from a non-US config is refused.
- `aws-cleaned` deployments from v2.3.0 stay recorded, and their networks stay reserved. Finishing their cleanup needs an administrator while cleanup is disabled.
- Do not start new cloud resources to work around old failures.
