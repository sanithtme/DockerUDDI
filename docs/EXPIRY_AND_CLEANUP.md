# Deployment expiry and cleanup: what exists and what is still required

For the controller administrator and whoever approves enabling automatic cleanup.

## What runs today

- **Recorded lifetime.** Every real deployment records `created_at` and `expires_at` (creation + `platform.lifetime_days`, default 30 since 2026-12-16, was 10; administrator-managed). Older records keep the `expires_at` they recorded; records without one fall back to `created_at` + 30 days.
- **One extension.** The SE can extend an active deployment once from step 4, by `platform.extension_days` (default 20; 0 switches it off). The new expiry is counted from the current expiry, or from now if that has passed. It is written under the engine's deployment lock, never while a job runs, and recorded as `extended_at`, `extended_by_days` and `expires_at_before_extension`.
- **Host expiry report.** `backend/src/demo_expiry.py` runs hourly from a systemd timer (`deploy/systemd/`), independent of SE browsers, shells and containers. It scans every runtime under the configured roots and writes `<shared>/expiry-report.json`, classifying each deployment that still owns cloud resources as `active`, `due-soon` (48 hours), `expired`, `unknown-expiry` or `unreadable`.
- **Visible to SEs.** The Demo Center shows the expiry date and the host scan result in step 5, and an "expired: cleanup due" warning.
- **Reservations stay held** until cleanup is verified, so an expired but undeleted deployment never has its networks reused.

## What does not run

Nothing is deleted automatically. `demo cleanup` refuses (`CLEANUP_ENABLED=False`); an administrator performs a reviewed cleanup. The verified AWS cleanup path (`cleanup_aws`, `aws-cleaned` until the CSP endpoint is verifiably absent) is kept and unit-tested for re-enabling.

## Required before enabling unattended cleanup

1. **CSP deletion contract.** Confirm, against a Stage tenant, the API calls that delete a deployment's universal service, endpoint, access location and PSK credentials, and how to verify each is gone. Paged listing (`_limit`/`_offset`) must be confirmed for the "verified absent" check.
2. **Service credential.** An unattended job cannot use an SE's interactive API key (held in memory only and gone after the session). Use a tenant-scoped service API key with the minimum roles, stored in a secret store the host job reads at run time (for example SSM Parameter Store SecureString or Secrets Manager, readable only by the controller's expiry role). Never store personal keys.
3. **Ownership checks.** Delete only resources whose IDs are recorded in the checkpoint and whose tags (`DeploymentId`, `ManagedBy`) match; never delete by name, age or missing owner. Legacy records need `demo migrate-realm` first.
4. **Locks.** The expiry job must take the same runtime and deployment locks as `demo deploy` and skip a deployment whose job is running.
5. **Order and verification.** AWS: VPNs, then customer gateways, then the demo client and its security group if the deployment has one (`dedicated_client` or legacy records); verify each is gone. CSP: access location, endpoint, universal service, credentials; verify. Keep the checkpoint and PSKs until both sides are verified, then mark `cleaned` and release the reservations (`demo_allocator.release`).
6. **Retries and reporting.** Retry with backoff; record each attempt in the checkpoint; never report CLEANED while anything remains.
7. **Live validation and approval.** Run the full sequence on a Stage deployment created for the purpose, with explicit approval, before switching `CLEANUP_ENABLED` on.

## Cost note

Until cleanup runs, a deployment's VPN connections, demo client (if any), storage, traffic and NIOS-XaaS service keep running and billing. The expiry report is the list to act on.
