# NIOS-XaaS Demo Platform: architecture alignment report

Repository assessment against the "Architecture Review and Implementation Alignment" brief.

- **Baseline:** `main` at `9a10888`, version 1.3.0 (`pyproject.toml`), assessed 2026-12-09.
- **Method:** source read of backend, frontend, installer, Docker, config, IAM examples and tests. The highest-impact findings were re-checked by hand against the code (marked **✔ checked**). The offline suite was run: 349 passed.
- **Not done:** no live AWS or Infoblox call was made. API behaviour (pagination, tag semantics, entitlement responses) is unverified wherever it is mentioned.

Classifications: **Verified** (implemented and covered by a test), **Unverified** (implemented, no test), **Partial**, **Missing**, **Defective**.

## Progress

| Batch | State | Notes |
|---|---|---|
| 1 Portal isolation | Fixed in the working tree | B1, B2, B4 and the image tag. 14 new tests; 363 offline tests passed; checked against real containers in WSL. See the release notes. B3 (authentication) remains for batch 7. |
| 2 Status truth | Fixed in the working tree | B5: route and DNS checks before READY; partial or tunnel-down deployments never shown as READY; traffic gated on confirmation; failed and source states in the GUI. 377 offline tests passed. Not run live. |
| 3 CSP safety | Fixed in the working tree | B6, B7: paged CSP listing (unverified against the live API), CREATE checkpointed immediately, ownership tags kept on UPDATE, retry-safe client and security group, CIDR check on every VPN reuse path, cleaned IDs never revived. 389 offline tests passed. |
| 4 Honest readiness | Done in the working tree (part 1 pushed) | B8: PASS/FAIL/UNVERIFIED with honest 401/403 handling, DNS/HTTPS/TLS split, disabled services skipped, AWS and controller check cards, administrator-managed AWS values, per-realm service locations stored and locked, UNKNOWN REALM with verified migration. 414 offline tests passed. |
| 5 Traffic correctness | Done | B10: normal DNS without threat domains, suspicious TIDE classes, scenarios offered match config, synthetic full-demo DHCP, one MAC-prefix rule, DORA counts. |
| 6 Shared allocator | Done | B9: SQLite registry shared by every runtime; atomic service/tunnel reservation across realms; plan leases; release after verified cleanup; unique MAC prefixes; host-wide DHCP lock. Verified across two containers in WSL. |
| 7 Authentication between SEs | Done (application level) | B3: per-workspace access codes (hashed, shown once, admin rotation), filtered list, every workspace route gated, legacy workspaces locked until an admin issues a code, per-container runtime token. Docker group/root on the host remain able to inspect containers. |
| 8 Expiry and cleanup | Report-only done; deletion blocked by design | B11 (partial): `expires_at` recorded, hourly host expiry report, GUI warnings, deployment and live-validation docs. Unattended deletion needs the CSP deletion contract, a service credential and live validation (docs/EXPIRY_AND_CLEANUP.md). |

## 1. Summary

The deployment engine is the strongest part of the codebase. It has:
- exact CSP endpoint ownership with no first-item fallback;
- one active deployment per runtime;
- BGP readiness matched by tunnel outside IP, requiring Status UP and at least one route;
- atomic checkpoints;
- realm pinning;
- cleanup deliberately disabled.

These are covered by tests.

The platform is **not ready for wider SE use**. The release blockers are:

1. **SEs are not isolated from each other in the GUI.**
   - The workspace manager can route one SE's API key and deploy requests to another SE's runtime when two workspace ports collide.
   - Neither web server has authentication, CSRF or `Host` protection.
2. **The GUI can show "Demo ready" when it isn't.**
   - A partial reconciliation (only the AWS side or only the CSP side found) is treated as verified.
   - No end-to-end DNS check runs before READY.
3. **CSP discovery assumes one page of results.** A list response is treated as complete, which can lead to a duplicate service on retry, or a false "verified absent" during cleanup.
4. **Readiness overstates what it checks.**
   - The "NIOS-XaaS" check calls the same endpoint as authentication.
   - Entitlements are inferred from HTTP 200.
   - AWS quotas, IAM and capacity are not checked.
5. **Normal DNS traffic sends TIDE threat domains,** and two Threat Defense scenarios fail with the generated config.
6. **No global network allocator.** A new deployment's /24 can be chosen by two runtimes (any realm) during the ~15 minutes before its customer gateways exist in AWS. The DHCP subnet is shared by all deployments.
7. **Cleanup and 10-day expiry are not implemented.** These need an approved credential design first.

## 2. Architecture as built

```mermaid
flowchart TD
  B[SE browser via SSM port forward] --> WM[workspace_web :8787<br/>Workspace Manager, host]
  WM -->|docker run per SE| C1[Container: demo web :port<br/>demo_web API + Demo Center]
  WM -->|HTTP proxy 127.0.0.1:port| C1
  C1 -->|start_job subprocess| L[demo_launcher]
  L --> U[unified_demo.py]
  U --> E[deployment/demo_tool.py<br/>CSP + AWS engine]
  U --> T[demo_cli: discovery, DNS, TD, DHCP, zones, IPAM]
  E -->|HTTPS Token| CSP[(Infoblox portal, pinned realm)]
  E -->|boto3, instance role| AWS[(Shared VPC / VGW / CGW / VPN, eu-north-1)]
  T -->|helpers: ibdemo-dnssend, dras| NX[NIOS-XaaS service IP over VPN/BGP]
  I[install-demo.sh] -.->|alternative CLI runtime, no web UI| C2[Container: sleep infinity]
```

GUI actions call the same backend code as the CLI: `demo_web.start_job` → `demo_launcher` → `unified_demo` → `demo_tool` / `demo_cli`. The duplicated orchestration is the readiness reconciliation in `demo_web/app.py:110-149`, which reimplements CSP ownership matching instead of calling the engine.

The two entry points have diverged:

| | Installer (`install-demo.sh`) | Workspace Manager (`demo_workspace.py`) |
|---|---|---|
| Image | `…backend-mvp:1.3.0` | `infoblox-nios-xaas-demo:2.2.0` (stale default) |
| Runtime ID | name + UTC time + random hex | workspace name only |
| Web UI | not started (`sleep infinity`) | `demo web foreground` |
| Write/CLI preflight, failed-container cleanup | yes | no |
| MAC prefix env, source fingerprint, registry | no | yes |

## 3. Requirement traceability matrix

Line numbers are at `9a10888`. `APP` = `backend/src/demo_web/app.py`, `WM` = `backend/src/workspace_web/app.py`, `WS` = `backend/src/demo_workspace.py`, `DT` = `backend/deployment/demo_tool.py`, `UD` = `backend/unified_demo.py`, `JS` = `frontend/static/app.js`.

### 3.1 Onboarding and runtimes (brief §3, §8)

| Requirement | Status | Evidence | Gap |
|---|---|---|---|
| First screen: SE, customer, realm, masked API key | Partial | Step 1 has name, customer and realm (`index.html:49-51`). The masked key is on step 2 (`index.html:97`). | The key is on a separate screen. |
| Four realms with canonical URLs | Verified | `demo_realm.py:11-16`; `tests/test_mvp_realms.py` | The brief lists `eu.csp`/`au.csp`. The correct hosts are `csp.eu`/`csp.au` (see §7). |
| One portal URL for every client; no other-realm retry; redirects refused | Verified | `check_runtime`, `NoRedirect`; `test_web_realms.py` | – |
| GUI creates or opens the runtime automatically | Unverified | `WM._run_install:32-95`; `WS.docker_args:115-129` | No install-job test. A failed health or setup step leaves the container running. |
| Unique runtime ID | Defective | Runtime ID is the workspace name (`WS:126`). Port is `sha256 % 1000` with no uniqueness check (`WS:21-23`) ✔ checked. | Collisions are possible. See blocker B1. |
| Per-runtime API key, never persisted | Unverified | `_session_api_key` (`APP:577-582`); access log disabled | Passed to child jobs as an environment variable. Readable by anyone who can reach the loopback port. |
| One SE cannot open or modify another's runtime | Missing | `WM` has no auth; `/api/workspaces` lists all SEs; the proxy forwards POSTs (`WM:112-114`) ✔ checked | Needs an authenticated broker (§6). |
| Installer fixes preserved | Verified (installer path) | `install-demo.sh:10-61`; mode 100755 | Portal path lacks the write/CLI preflight and cleanup. Four scripts are mode 100644 ✔ checked. |
| No `--privileged` or `chmod 777` | Verified | grep; `test_containers_allow_only_the_helper_capabilities` | – |
| Effective capabilities under non-root | Verified (WSL) | CapEff=0; file-capability helpers; WSL end-to-end run | Not run on the controller. |
| Container resource limits and capacity checks | Missing | No `--cpus`/`--memory`/`--pids-limit`; no host checks | One runtime can exhaust the host. |
| Refresh or close cannot duplicate jobs | Unverified | One `_current` job under `_lock` (`APP:205-218`) | Job state is lost on web-server restart. |
| View logs / download reports / new demo | Partial / Missing / Partial | 400-line log tail in `/api/state`; no report download; step-1 form reusable | Same-name reuse with a different customer recreates the container ✔ checked. |

### 3.2 Readiness (brief §4)

Infoblox calls made: `GET /api/universalinfra/v1/endpoints/` (twice), `GET /api/atcfw/v1/security_policies`, `GET /api/ddi/v1/dns/view`, `GET /api/ddi/v1/ipam/ip_space`, `POST /api/v1/assets/search`, `GET /tide/api/data/threats/state` (`APP:168-176`). AWS: `sts:GetCallerIdentity` and `Describe{Vpcs,Subnets,RouteTables}` via `doctor` (`DT:484-490`). None of these is covered by a test.

| Check | Status | Evidence / gap |
|---|---|---|
| Portal DNS, HTTPS, TLS as separate results | Missing | All folded into one "connectivity" error inside the auth card. The GUI then says the key was "rejected" (`JS:420`). |
| API key authentication | Unverified | `APP:176`. 401 and 403 are distinguished in the GUI probe only. |
| Tenant identification | Missing | No current-user or tenant call. |
| NIOS-XaaS licence | **Defective** | Same request as the auth check (`APP:169` vs `:176`) ✔ checked, so it always passes once auth passes. |
| DNS / DHCP / TD entitlement | Partial | HTTP 200 on a list API is treated as an entitlement. 403 is shown as FAIL, never UNVERIFIED. These checks block deploy even when the service is disabled ✔ checked. |
| Asset Insights, TIDE | Unverified | Optional ("traffic" scope). |
| Endpoint sizes, service locations, capacity | Missing | Static S/M/L list; no catalogue or capacity call. |
| AWS IAM, VGW, VPN/CGW/EC2 quotas, propagation prerequisites | Missing | `doctor` passes even when the shared VPC is absent (`DT:311`). |
| Available service networks / tunnel CIDRs | Partial | Computed at plan time only, not shown in readiness. |
| Controller: Docker, CPU, RAM, disk, runtime capacity | Missing | Only workspace permissions and traffic helpers are checked. |
| Deploy blocked server-side on failure | Unverified | `APP:606-611` re-runs readiness and returns 412. |

### 3.3 Service location (brief §5)

| Requirement | Status | Evidence / gap |
|---|---|---|
| Independent of realm; not hardcoded | Partial | `infoblox.service_location`, free text. Frankfurt is only the template default (`config/unified.example.yaml:20`). |
| Catalogue or admin-maintained list | Missing | No catalogue call, no admin list, no per-realm validation. Known from live tests: Stage rejected Frankfurt and accepted N. Virginia. |
| Not confused with `/accesslocations` | Verified | `/accesslocations` is used only for the deployment's own Cloud VPN site (`DT:140-147`). |
| Location change blocked for a provisioned deployment | Defective | Locked in the GUI only. Not stored in the plan or checkpoint. A changed value is ignored silently on resume. The lock lifts at `aws-cleaned` while the CSP service may still exist. |

### 3.4 Deployment workflow (brief §6, §9)

| Step | Status | Evidence / gap |
|---|---|---|
| Unique deployment ID | Unverified | `demo-<UTC>-<6 hex>` (`DT:29`) |
| Reserve service network and tunnel CIDRs | Partial | Counts every realm's AWS resources plus local checkpoints. Saved plans are re-checked before execution (`DT:278-290`, tested). **Not atomic across runtimes.** |
| Plan | Unverified | Includes `portal_url`; omits service location. |
| Provision NIOS-XaaS; enable DNS/DHCP/TD | Partial | CREATE requests DNS only. UPDATE adds DHCP and DFP plus the named policy (no silent fallback; tested). **UPDATE sends `tags: {}`** for the universal service and endpoint ✔ checked. Live effect unknown. |
| Access locations and tunnels | Verified | Primary and secondary mapped by name (tested). |
| CGW / VPN create or reconcile with ownership | Partial | Verified reuse needs CGW, VGW and CIDR (tested). Two fallbacks adopt a deployment-tagged VPN without the CIDR check (`DT:387-400`) ✔ checked. |
| Dedicated client | Defective | Lookup ignores `stopping` instances. The security group name is fixed, so a retry fails with Duplicate ✔ checked. |
| Route propagation enabled **and verified** | Partial | Enabled only (`DT:445-449`). |
| IPsec / BGP wait | Verified | Matched by outside IP; Status UP and routes ≥1 on every tunnel; persisted every poll. Does not depend on the "IPSEC IS UP" text. The case "UP with 0 routes" has no explicit test. |
| End-to-end service check before READY | Missing | READY is set right after BGP (`DT:636`). |
| Exact CSP discovery (`result` / `results`) | Partial | Both shapes handled; ambiguity blocks; unrelated endpoints ignored (tested). **No pagination**, and every list is treated as complete ✔ checked. CSP IDs are saved only after provisioning completes. |
| One selection mechanism for every command | Partial | `status`, `cleanup` and `traffic` each select differently. The GUI silently picks the newest of several active records (`APP:51-53`). |
| Stale plan cannot override active | Verified | Selection tests. A leftover plan can still revive a cleaned ID (`DT:532`). |
| Legacy checkpoint realm | Implemented as US | The brief asks for UNKNOWN REALM plus migration (§7). |

### 3.5 Assets and traffic (brief §7)

| Requirement | Status | Evidence / gap |
|---|---|---|
| Asset Insights retrieval | Verified | Paging and retry (`asset_discovery/client.py`; `test_discovery_store`). |
| Correlation and correlated count | Partial | Dedupe by `asset_id` only. IP/hostname correlation is off in the generated config. No "correlated" count in the GUI. Stale assets are never removed. |
| DNS against the private service IP only | Verified | `allowed_dns_servers=[service IP]`; public targets refused (tests). |
| DNS volume, duration and stats | Partial | Bounded and configurable. Timeouts have no counter of their own. Spoof mode counts each send as OK. |
| **Normal DNS content** | **Defective** | The generated `dns.domains_file` is the TIDE threat snapshot (`UD:104`), so "normal" traffic queries threat domains ✔ checked. |
| TD scenarios | Defective | `suspicious-domain` needs a `suspicious` category the generated config never sets. `high-volume-dns` is offered in the GUI but not enabled. |
| TD security activity verified | Missing | No security-events API. The GUI says to check the portal. |
| DHCP synthetic identities and DORA | Verified | Native DORA and `dras` (tests); per-runtime MAC prefix; IP space `demo-<id>`. |
| DHCP per-deployment network/range; lease verification; D/O/R/A counts | Partial / Missing | Subnet and range are a shared default (10.40.0.0/24). Leases are read only on request and not matched against synthetic MACs. No D/O/R/A counts. "Full demo" DHCP uses Asset Insights MACs (`orchestrator/runner.py:191`). The default relay address is likely outside the scope (needs a live check). |
| Modules rerunnable independently | Verified | Separate jobs; validated actions (`test_web_insights`). |

### 3.6 Status, cleanup, capacity, security (brief §11-§15)

| Requirement | Status | Evidence / gap |
|---|---|---|
| Continuous progress | Partial | Polling `/api/state` every 2 s plus a raw log tail. No structured events. |
| Live vs checkpoint distinguished | Missing in GUI | The CLI labels checkpoint data; the GUI does not. |
| **No false READY** | **Defective** | A `partial` reconciliation returns `verified:true` (`APP:147-149`), and `/api/state` then shows the record. The UI derives READY from the saved phase ✔ checked. The cached readiness never expires. |
| Failed state shown | Defective | Provisioning phases have no failed state; a failed job shows "Resumable". |
| Secrets never displayed | Partial | PSKs and the Authorization header are never printed (tested). The raw job log and readiness output reach the GUI unredacted. Asset Insights errors include up to 200 bytes of response body. |
| Cleanup | Disabled (by design) | `CLEANUP_ENABLED=False`. `cleanup_aws` only removes resources recorded in the checkpoint. No CSP, zone or IPAM deletion. |
| 10-day expiry, `expires_at`, scheduler | Missing | No field, no scheduler, no credential design. |
| Capacity-aware creation and queueing | Missing | – |
| Dependency hygiene and SCA | Partial | `pyproject` and `requirements` match (lower bounds). No lock file. pip-audit is manual only. CI `ruff` points at a non-existent path, and `unittest discover` skips the pytest-style tests. |
| Git and Docker contexts free of artifacts | Partial | `.dockerignore` is good. Git tracks `.scannerwork/*`, `*.egg-info/*` and `sonar-project.properties` ✔ checked. `.gitignore` lacks them. |
| IAM least privilege | Partial | Example controller policy uses `Resource:"*"` for create/delete/terminate with no `ManagedBy` tag condition. The demo-client policy has an empty statement list. |

## 4. Security risks and release blockers

| ID | Severity | Finding | Effect |
|---|---|---|---|
| B1 | P0 | Workspace port collision. `wait_health` and `_proxy` don't verify which runtime answers ✔ checked | SE B's key, deploys and inventory land in SE A's runtime. Probability passes 50% at about 37 workspaces. |
| B2 | P0 | No CSRF, `Host` or `Origin` checks. JSON is parsed whatever the `Content-Type` | Any web page the SE visits can POST `run/deploy` to `127.0.0.1` (billable). DNS rebinding can read state. |
| B3 | P0 | No authentication between SEs on the shared host | Any host user, or anyone with a port forward, can drive any runtime. |
| B4 | P0 | Customer-label change runs `docker rm -f` with no running-job check ✔ checked | A deployment can be killed mid-flight. |
| B5 | P0 | False READY from a partial reconciliation ✔ checked; no end-to-end check | The SE demos a deployment that isn't working. |
| B6 | P0 | Unpaginated CSP lists treated as complete ✔ checked | Duplicate universal service on retry. False "verified absent" could delete PSKs once cleanup is enabled. |
| B7 | P0 | UPDATE sends empty tags ✔ checked | May strip the `deployment-id` ownership tag (needs a live read-back). |
| B8 | P0 | Readiness: NIOS-XaaS check duplicates auth ✔ checked; HTTP 200 counted as an entitlement; no AWS quota/IAM checks | Deployment starts without its prerequisites. |
| B9 | P0 | No atomic cross-runtime allocator; shared DHCP subnet | Overlapping BGP routes or DHCP scopes across concurrent demos. |
| B10 | P0 | Normal DNS uses threat domains ✔ checked; TD scenarios misconfigured | The demo shows the wrong story; Security Activity is polluted. |
| B11 | P0 (blocked) | Cleanup and expiry not implemented | Cost accrues; needs a credential decision. |
| R1 | P1 | API key in child-process environment; unredacted job logs in the GUI | Local disclosure. |
| R2 | P1 | Portal image tag `2.2.0` vs installer `1.3.0` ✔ checked | Two images; confusing operations. |
| R3 | P1 | No resource limits or capacity checks | Host exhaustion. |
| R4 | P1 | Tracked Sonar/egg-info artifacts; four non-executable scripts ✔ checked | Hygiene; local server details in Git. |
| R5 | P1 | MAC prefix only 16 bits | Synthetic DHCP clients can collide across runtimes. |

## 5. Implementation plan (incremental, backend first)

Each batch ships with tests and stays offline. Nothing is provisioned live without approval.

| Batch | Scope | Closes |
|---|---|---|
| 1 | Portal isolation:<br/>• unique port allocation under a registry lock<br/>• runtime-identity header checked by the container and by `wait_health`<br/>• `Host`/`Origin` allow-list plus a required custom header on POST (both servers)<br/>• no container recreate while a job runs<br/>• single image tag | B1, B2, B4, R2 |
| 2 | Status truth:<br/>• `partial` is not verified<br/>• readiness cache expiry<br/>• failed state shown<br/>• live vs checkpoint labels<br/>• end-to-end DNS check from the controller to the service IP before READY<br/>• route propagation verified | B5 |
| 3 | CSP safety:<br/>• pagination-aware listing, treated as incomplete unless proven complete<br/>• CSP IDs checkpointed right after the CREATE response<br/>• ownership tags preserved on UPDATE<br/>• client and security group idempotent<br/>• CIDR check on every VPN reuse path<br/>• cleaned IDs never revived | B6, B7 |
| 4 | Honest readiness:<br/>• DNS/HTTPS/TLS split<br/>• PASS / FAIL / UNVERIFIED with 401 vs 403<br/>• disabled services don't block<br/>• AWS VGW, quota and IAM probes<br/>• controller capacity<br/>• per-realm admin location list, stored in plan and checkpoint and locked | B8, §3.3 |
| 5 | Traffic correctness:<br/>• separate normal-domain source<br/>• TD categories fixed<br/>• scenario list matches config<br/>• synthetic MACs for full-demo DHCP<br/>• D/O/R/A counters<br/>• lease match | B10 |
| 6 | Host allocator: SQLite at the runtime root, mounted read-write only for reservations. Covers service /24, tunnel /30s, DHCP scope and MAC prefix, with leases and release only after verified cleanup. | B9, R5 |
| 7 | Authenticated broker: SSO identity from the SSM session or a per-SE token, no direct container ports, workspace ownership in the registry. **Needs your decision on the identity source.** | B3 |
| 8 | Cleanup and 10-day expiry: `expires_at`; host scheduler; CSP deletion contract; credential mechanism. **Needs an approved credential design and live validation.** | B11 |

## 6. Decisions needed

1. **Identity for the broker (batch 7):**
   - the SSM session's SSO ARN, through a host-side session hook;
   - per-SE tokens issued by an administrator;
   - or separate controllers or Unix accounts per SE.
2. **Unattended CSP cleanup credential (batch 8):** a tenant-scoped service API key in a secret store, or manual follow-up for the CSP side.
3. **Service locations:** confirm an admin-maintained list per realm (no verified catalogue API was found in the code), seeded with the live results: Stage → AWS US (N. Virginia).
4. **Live verification (read-only, needs approval):** confirm CSP list pagination parameters and UPDATE tag semantics against a Stage tenant before batch 3 is relied on.

## 7. Where the brief and the verified facts differ

- **EU and Sydney URLs:** the brief lists `eu.csp.infoblox.com` and `au.csp.infoblox.com`. Infoblox documentation and the engineering endpoint inventory use **`csp.eu.infoblox.com`** and **`csp.au.infoblox.com`**, which is what the code uses.
- **FedRAMP** (`csp.infoblox-fedcloud.com`) is not offered. NIOS-XaaS is not deployed in FedRAMP clusters (DCG-4378), and its compliance feature was deferred (PTOPA-19667).
- **Legacy checkpoints** without realm metadata are treated as US today. The brief asks for UNKNOWN REALM plus a verified migration; this is planned for batch 4.
- **Onboarding** asks for the API key on step 2, not on the first screen.

## 8. Test evidence and gaps

18 test files, about 351 tests. The offline suite passed with 349 tests at `9a10888`. The pytest-style tests are not run by CI.

Covered:
- lifecycle selection, CSP ownership, VPN reuse, BGP wait, blocked cleanup;
- realms;
- DHCP native, providers and synthetic;
- discovery store;
- DNS/TD generators and guards;
- EDNS, IPAM, zones, TIDE;
- traffic helpers;
- web insights and realm locking.

Not covered:
- `run_readiness`, `_reconcile_state`, `/api/state` visibility;
- `workspace_web` request handling and install jobs;
- concurrency and races;
- frontend JavaScript;
- a Docker smoke test in CI;
- a live validation checklist.

Docker and helper checks were run by hand in WSL (Docker 29.1.3); they are not on the controller and not in CI.
