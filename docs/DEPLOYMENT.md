# Deploying and upgrading the NIOS-XaaS demo controller

For the controller administrator. Applies to `main` after the architecture review batches (v1.3.0 line). Nothing here provisions cloud resources; SE deployments start only from the Demo Center or `demo deploy`.

## 1. Before you upgrade

| Check | Why |
|---|---|
| No deploy or traffic job running in any runtime | Runtimes are recreated during the upgrade. The Workspace Manager defers recreation while a job runs, but the installer path does not. |
| Note every runtime that has a deployment (`docker ps --filter name=infoblox-demo-`, then `demo status` inside each) | Legacy records need `demo migrate-realm` (section 5). |
| The controller IAM role allows `ec2:DescribeInstanceAttribute` | New: the readiness card "Traffic path from this controller" reads the controller's own source/destination check. Without it the card shows UNVERIFIED (it does not block). |
| Decide where demo traffic runs (`platform.traffic_execution`) | Default `controller_container`: traffic runs from the SE's runtime on the controller and **no client EC2 is launched**. `dedicated_client` restores the per-deployment t3.micro client and needs `RunInstances`, `CreateSecurityGroup`, `StartInstances`, `ssm:GetParameter` and `iam:PassRole` (see the `DedicatedClientOnly*` statements in `docs/iam/controller-role-policy.example.json`). Deployments that already have a client keep `dedicated_client`; nothing is terminated. |
| DNS source mode default is now `edns` | New workspaces send EDNS Client Subnet queries from the controller's own address. `spoof` (device source IPs) is dropped by AWS while the controller's source/destination check is on. Existing workspace `config.yaml` files keep their current `dns_source_mode` until changed in step 3. |
| Optional: `servicequotas:ListServiceQuotas` | Without it the readiness quota card shows UNVERIFIED (it does not block). |

## 2. Shared directories (once per controller)

```bash
sudo mkdir -p /var/lib/infoblox-nios-xaas-demo-shared
sudo chown "$(id -u):$(id -g)" /var/lib/infoblox-nios-xaas-demo-shared   # the account the demo containers run as
sudo chmod 700 /var/lib/infoblox-nios-xaas-demo-shared
```

This directory holds the reservation registry (`allocations.db`), the DHCP lock and the expiry report. Every runtime mounts it at `/registry`. The installer creates it if missing.

## 3. Code and image

```bash
sudo systemctl enable --now docker           # Docker starts at every boot; the portal service requires it
cd /home/ssm-user/uddi-xaas/DockerUDDI      # your checkout
git pull --ff-only
docker build -t infoblox-nios-xaas-demo-backend-mvp:1.3.0 .
```

To keep SEs out of the controller shell and Docker (port forward only, portal as a service account), follow `docs/ACCESS_AND_PERMISSIONS.md`.

After a controller reboot nothing is started by hand. Docker and the portal are enabled at boot, and workspace containers run with `--restart unless-stopped`. SEs paste their API key again, and a deploy that was running is resumed from step 4.

Both the installer and the Workspace Manager use this image tag.

Install the Python commands (`demo-portal`, `demo-workspace`) in the host virtual environment, then run the portal as a service. Do this once per controller, however many SEs use it. Adjust `User=` and the paths in the unit first:

```bash
source ~/.venvs/uddi-demo/bin/activate
python -m pip install -e .
pkill -f demo-portal; pkill -f workspace_web_launcher        # stop any portal started by hand
sudo cp deploy/systemd/infoblox-demo-portal.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now infoblox-demo-portal
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/     # expect 200
```

On later upgrades, after `pip install -e .` and `docker build`: `sudo systemctl restart infoblox-demo-portal`. Logs: `journalctl -u infoblox-demo-portal -n 50`.

## 4. Recreate runtimes

- **Workspace Manager runtimes:** open each workspace in the Demo Center (or `demo-workspace start NAME`). Out-of-date containers are flagged as drift (older image, missing `/registry` mount, missing runtime token) and recreated when idle. The workspace directory and deployment records are kept.
- **Installer runtimes:** `install-demo.sh` creates a new runtime each time. Create a new one for new demos; an existing installer runtime keeps working without the shared registry, with a warning on every deploy.

## 5. Migrate existing records and workspaces

1. **Legacy deployment records** (no realm recorded) are refused as UNKNOWN REALM. Inside the runtime that owns each one, with the tenant API key loaded:
   ```bash
   demo migrate-realm --deployment-id demo-YYYYMMDD-HHMMSS-xxxxxx
   ```
   It records the workspace's realm only if that portal lists the deployment's own NIOS-XaaS endpoint (or the record never created one).
2. **Workspace access codes.** Workspaces created before access codes are locked in the Demo Center. Issue one per workspace and give it to its owner:
   ```bash
   cd backend/src && python3 demo_workspace_launcher.py issue-code NAME
   ```
3. **Service locations.** Review `config/service_locations.yaml`. Confirm the exact Stage name (`AWS US East (N. Virginia)` is seeded from the documentation's naming pattern), and add the names confirmed for EU and Sydney.
4. **Shared AWS network.** Readiness FAILS and `demo deploy` refuses when the shared VPC, subnet, route table or VGW is missing; SE deployments never create them. To create them once, an administrator runs a deploy with `INFOBLOX_DEMO_ADMIN_BOOTSTRAP=1` under a role that has `docs/iam/admin-bootstrap-policy.example.json`, or creates them by hand with the `ManagedBy=Infoblox-Sales-Demo` tag.
5. **IAM.** Compare the controller role with `docs/iam/controller-role-policy.example.json`: deletes, terminate and start are limited to `ManagedBy=Infoblox-Sales-Demo` resources, `ec2:StartInstances` is new, and shared-network creation is no longer needed by the controller role.

## 6. Expiry report (host timer)

```bash
sudo cp deploy/systemd/infoblox-demo-expiry.{service,timer} /etc/systemd/system/
sudoedit /etc/systemd/system/infoblox-demo-expiry.service   # set User= and the repository path
sudo systemctl daemon-reload && sudo systemctl enable --now infoblox-demo-expiry.timer
systemctl list-timers infoblox-demo-expiry.timer
```

It writes `/var/lib/infoblox-nios-xaas-demo-shared/expiry-report.json` hourly and deletes nothing. See [EXPIRY_AND_CLEANUP.md](EXPIRY_AND_CLEANUP.md).

## 7. Verify

- Demo Center step 2 on one workspace per realm you use: every card PASS or UNVERIFIED, none FAIL.
- `python3 backend/src/demo_expiry.py` lists the deployments that still own cloud resources.
- Then work through [LIVE_VALIDATION_CHECKLIST.md](LIVE_VALIDATION_CHECKLIST.md) before telling SEs the controller is ready.

## Rollback

Check out the previous commit, rebuild the image and recreate runtimes. Deployment records written by this release carry extra fields (`service_location`, `expires_at`, `service_checks`, `csp_create_posted_at`) that older code ignores. Reservations in `allocations.db` are ignored by older code.
