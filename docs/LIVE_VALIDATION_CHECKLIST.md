# Live validation checklist

For whoever validates a controller before SEs use it. Everything below was tested offline (445+ unit and integration tests, plus Docker checks in WSL) but **not** against live AWS or Infoblox. Run each item with explicit approval, on a Stage tenant first. Record the result and date next to each line.

## Read-only checks (no cloud changes)

| # | Check | How | Expected |
|---|---|---|---|
| R1 | CSP list paging | `GET /api/universalinfra/v1/endpoints?_limit=2&_offset=0`, then `_offset=2` | Different pages; a short last page. If the API rejects or ignores the parameters, discovery falls back with a warning and cleanup can never record "verified absent". |
| R2 | Readiness in each realm you use | Demo Center step 2 | Every card PASS or UNVERIFIED; 401/403 described correctly; DNS and TLS cards PASS. |
| R3 | AWS check cards | Step 2 on the controller | Shared VPC, subnet, route table and VGW PASS; EC2 dry runs PASS; quotas PASS or UNVERIFIED. |
| R4 | Stage service-location name | Infoblox Portal (Stage) service location list | Matches `config/service_locations.yaml` exactly. Add EU and Sydney names. |
| R5 | TIDE class names | `demo td fetch`, then inspect `state/tide_domains.json` notes | `threat_defense.tide.suspicious_classes` matches the tenant's class names. |
| R6 | Access codes | Create a workspace, open it from a second browser with and without the code | 401/403 without; opens with. Other SEs' workspaces not listed. |
| R7 | Container runtime token | `curl 127.0.0.1:<port>/api/state` on the controller | HTTP 401. |
| R9 | VPN connections on the shared VGW | Step 2 card; compare with `aws ec2 describe-vpn-connections --filters Name=vpn-gateway-id,Values=<vgw> --query 'VpnConnections[?State!=`deleted`].VpnConnectionId'` | Count matches; FAIL when fewer than 2 slots are left, listing the holding deployment IDs. A real deploy then stops before the NIOS-XaaS service is created. |
| R8 | Traffic path from this controller | Step 2 card; compare with `aws ec2 describe-instance-attribute --attribute sourceDestCheck` for the controller | PASS when the controller is in the shared subnet; FAIL only with spoof mode while the source/destination check is on. |

## Deployment checks (create resources: approval needed)

| # | Check | Expected |
|---|---|---|
| D1 | `demo deploy --dry-run --new`, then deploy the plan, on Stage at the listed location | READY only after BGP, routes and DNS pass; `service_checks` saved with all three. |
| D2 | UPDATE keeps ownership tags | After deploy, read the universal service back: `managed-by` and `deployment-id` tags present, name unchanged. |
| D3 | Route check | The shared route table has an active route to the service IP via the VGW. |
| D4 | DNS check | `service_dns_check` answer recorded; `dig @<service-ip> host1.<short id>.acmesystems.com` from the controller works. |
| D5 | Interrupt during provisioning | Stop the job after CREATE; resume waits for the same endpoint; no second universal service. |
| D6 | Two concurrent deployments (two runtimes, two realms) | Different service networks and tunnel CIDRs; both recorded in `allocations.db`. |
| D7 | BGP attention | If BGP does not come up: exit 3, "Connectivity attention" with the reason, resumable. |
| D8 | Status truth | Stop one tunnel (or wait for a failure): Demo Center shows "Recorded as ready, not confirmed live" after a re-check; traffic refused. |

## Traffic checks

| # | Check | Expected |
|---|---|---|
| T0 | Controller-container mode (default) | Deploy launches no EC2 instance; `demo status` shows "Traffic: this runtime"; DNS (EDNS), TD and DHCP traffic reach the service IP from the controller. |
| T1 | Normal DNS | Queries only configured normal names and demo zone records; none of the TIDE domains. |
| T2 | Threat Defense scenarios | blocked-domain and suspicious-domain hits appear in Security Activity; suspicious only if the snapshot has suspicious-class domains. |
| T3 | DHCP synthetic | The DHCP tab first creates the IP space (named after the deployment ID), subnet and range on the deployment's DHCP host; the DHCP demo scope contains the relay address (the run refuses otherwise); DORA counts D1 O1 R1 A1 per client; leases visible with "Read leases back". |
| T3a | DHCP synthetic, per-client result | Done by hand 2026-12-14 (one client, dras from the container): D1 O1 R1 A1, lease 10.10.1.200, visible in the Portal after a few minutes. Still to run with the release: `demo dhcp synthetic --count 10` gives 10 distinct leases in the range, totals line matches, "in portal: confirmed" reaches 10 within `dhcp.lease_check_seconds` (or the rest show "not visible yet"), hostnames `dhcp-<short id>-NNNN`, MACs with this runtime's prefix; a second run reuses the same identities without NAKs. |
| T3b | DHCP with zero Asset Insights assets | `demo traffic` shows "Assets discovered: 0", DNS/TD SKIPPED, the DHCP stage still runs and reports the totals. |
| T3c | Earlier IP space | On a deployment whose DHCP host was assigned to `demo-demo-<id>` by an older release, `demo ipam apply --dry-run` shows that space as existing and the note "using this deployment's earlier IP space". |
| T3d | Checks before sending | With UDP 67 held by another process, or the relay set to an address the host does not own, the run stops with that reason and sends nothing. |
| T5 | DNS and DHCP mapping | After READY, `demo map` (automatic in the Demo Center) creates `<short id>.acmesystems.com` on this deployment's DNS host and both names answer authoritatively from the service IP; the IP space named after the deployment holds the controller's subnet with range .200-.220 on its DHCP host; step 5 shows both cards as Mapped; a second deployment gets its own zone and IP space. |
| T4 | Two runtimes sending DHCP | The second waits for the host-wide lock instead of failing on UDP 67. |

## Verified Access publication (only if published; see docs/PUBLIC_ACCESS_VERIFIED_ACCESS.md)

| # | Check | Expected |
|---|---|---|
| V1 | Open the application domain, sign in with Okta | Demo Center loads; rail footer names the signed-in user. |
| V2 | Signed identity format | The portal accepts the real `x-amzn-ava-user-context` (signer, kid, ES384 as documented); no 401 after sign-in. |
| V3 | Second user | First user's workspace not listed; opening it by name returns 403, also with its access code. |
| V4 | Direct access inside the VPC | `curl http://<controller-private-ip>:8787/` returns 401. |
| V5 | Host header | Requests are not refused as "Host not allowed" (check whether Verified Access preserves Host; adjust `INFOBLOX_DEMO_WEB_ALLOWED_HOSTS`). |

## Not to run until approved separately

- Any cleanup (`CLEANUP_ENABLED` stays False) — see [EXPIRY_AND_CLEANUP.md](EXPIRY_AND_CLEANUP.md).
