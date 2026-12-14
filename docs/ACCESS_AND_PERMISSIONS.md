# Access and permissions: SEs and administrators

For the AWS account administrator and the controller administrator. Nothing here has been applied to a live account or controller; every step needs the usual approvals.

## Why

By default every SSM shell on the controller runs as `ssm-user`, and `ssm-user` is in the `docker` group, which is equivalent to root. Anyone who can open a shell can stop or start any SE's container, read every workspace, and issue the administrator code. Access codes and the administrator code only separate people inside the browser.

## Target model

| | SE | Administrator |
|---|---|---|
| Demo Center in the browser | Own workspaces only | Administrator view (administrator code, or the SSO admin list) |
| SSM session to the controller | Port forward to 8787 only, through `InfobloxDemoCenter-PortForward` | Port forward and shell |
| Linux account on the controller | None | Their own account through SSM Run As, with `sudo` |
| Docker, `demo-workspace`, workspace files | No | Through the service account `infoblox-demo` |

The Demo Center portal and every workspace container run as the service account `infoblox-demo`. It is the only account in the `docker` group, it owns `/var/lib/infoblox-nios-xaas-demo*`, and nobody logs in as it. The portal still starts and stops each SE's container for them, limited to their own workspace.

With the Demo Center published through Verified Access and Okta (`docs/PUBLIC_ACCESS_VERIFIED_ACCESS.md`), SEs need no AWS access at all; only administrators keep SSM.

## 1. AWS (account administrator)

### SSM document: port 8787 only

`deploy/ssm/InfobloxDemoCenter-PortForward.json` is a Session document that forwards a local port to port 8787 on the instance. The remote port is fixed; the SE can choose only the local port.

```bash
aws ssm create-document --region eu-north-1 \
  --name InfobloxDemoCenter-PortForward --document-type Session --document-format JSON \
  --content file://deploy/ssm/InfobloxDemoCenter-PortForward.json
```

### SE permission set

`docs/iam/se-ssm-policy.example.json`:

- Allows `ssm:StartSession` on the controller with `InfobloxDemoCenter-PortForward` only.
- The condition `ssm:SessionDocumentAccessCheck = true` stops a session request that names no document from falling back to a shell.
- Denies every other session document (shell, SSH, the generic port-forward documents) and `ssm:SendCommand`.
- Allows reading the controller's status.

It must **replace** the SEs' current access. An SE who keeps AWSAdministratorAccess can undo any of this.

### Administrator permission set

`docs/iam/admin-ssm-policy.example.json` allows the shell document and the port-forward document on the controller, plus starting and stopping the controller instance.

### Run As for administrators

1. In Session Manager preferences, turn on **Run As support for Linux instances**.
2. Give the administrators' principal the tag `SSMSessionRunAs = demo-admin`: a tag on the IAM role or user, or a session tag passed from IAM Identity Center (attributes for access control).
3. Create the Linux account on the controller (section 2, step 1).

Administrator shells then run as `demo-admin` instead of `ssm-user`, so actions on the controller are tied to that login.

## 2. Controller (administrator, one time)

Do this when no deploy or traffic run is in progress in any workspace; check step 4 and step 6 of each workspace in the Demo Center. Workspace files, configs and deployment records are kept. SEs paste their API key again afterwards.

**Step 1. Accounts.**

```bash
# Service account: owns the demo data and Docker access; no login shell
sudo useradd --system --create-home --home-dir /opt/infoblox-demo --shell /sbin/nologin infoblox-demo
sudo usermod -aG docker infoblox-demo

# Administrator account for SSM Run As
sudo useradd --create-home demo-admin
echo 'demo-admin ALL=(ALL) NOPASSWD:ALL' | sudo tee /etc/sudoers.d/demo-admin
sudo chmod 440 /etc/sudoers.d/demo-admin
```

**Step 2. Code and Python environment owned by the service account.**

```bash
sudo -u infoblox-demo -H git clone https://github.com/sanithtme/DockerUDDI.git /opt/infoblox-demo/DockerUDDI
sudo -u infoblox-demo -H python3.11 -m venv /opt/infoblox-demo/venv
sudo -u infoblox-demo -H /opt/infoblox-demo/venv/bin/python -m pip install -e /opt/infoblox-demo/DockerUDDI
sudo -u infoblox-demo -H docker build -t infoblox-nios-xaas-demo-backend-mvp:1.3.0 /opt/infoblox-demo/DockerUDDI
```

With Verified Access, install the extra as well: `pip install -e "/opt/infoblox-demo/DockerUDDI[sso]"`.

**Step 3. Stop the portal and the workspaces** (still as the current account, which has Docker access).

```bash
source ~/.venvs/uddi-demo/bin/activate
demo-workspace list | grep '"workspace"'
sudo systemctl stop infoblox-demo-portal
demo-workspace stop <workspace>              # repeat for each workspace
```

**Step 4. Hand the demo data to the service account.**

```bash
sudo chown -R infoblox-demo:infoblox-demo /var/lib/infoblox-nios-xaas-demo /var/lib/infoblox-nios-xaas-demo-shared
```

This includes the workspace registry, access-code and administrator-code hashes, every workspace directory and the shared reservation registry.

**Step 5. Run the portal and the expiry report as the service account.**

```bash
cd /opt/infoblox-demo/DockerUDDI
sudo mkdir -p /etc/systemd/system/infoblox-demo-portal.service.d /etc/systemd/system/infoblox-demo-expiry.service.d
sudo cp deploy/systemd/service-account/portal.conf /etc/systemd/system/infoblox-demo-portal.service.d/service-account.conf
sudo cp deploy/systemd/service-account/expiry.conf /etc/systemd/system/infoblox-demo-expiry.service.d/service-account.conf
sudo systemctl daemon-reload
sudo systemctl start infoblox-demo-portal
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/     # expect 200
```

**Step 6. Start the workspaces again.** They are recreated to run as the service account.

```bash
sudo -u infoblox-demo -H /opt/infoblox-demo/venv/bin/demo-workspace start <workspace>   # repeat for each
```

**Step 7. Remove Docker access from `ssm-user`.**

```bash
sudo gpasswd -d ssm-user docker
```

The SSM agent also gives `ssm-user` passwordless sudo in `/etc/sudoers.d/ssm-agent-users`. Once administrators use Run As, remove or comment out that line, and check it again after SSM agent updates.

Runtimes created with `install-demo.sh` (under `/var/lib/infoblox-nios-xaas-demo-mvp`) are not moved. Leave them, or recreate them as Demo Center workspaces.

## 3. Administrator commands afterwards

In an administrator shell (`demo-admin`):

```bash
alias dw='sudo -u infoblox-demo -H /opt/infoblox-demo/venv/bin/demo-workspace'
dw list
dw admin-code                                  # administrator code, shown once
dw stop <workspace>; dw start <workspace>
sudo docker exec -it infoblox-demo-<workspace> bash
```

Update the controller:

```bash
sudo -u infoblox-demo -H git -C /opt/infoblox-demo/DockerUDDI pull --ff-only
sudo -u infoblox-demo -H /opt/infoblox-demo/venv/bin/python -m pip install -e /opt/infoblox-demo/DockerUDDI
sudo -u infoblox-demo -H docker build -t infoblox-nios-xaas-demo-backend-mvp:1.3.0 /opt/infoblox-demo/DockerUDDI
sudo systemctl restart infoblox-demo-portal
```

## 4. SE command after the change

```powershell
aws ssm start-session --target <controller-instance-id> --region eu-north-1 --profile infoblox-sales `
  --document-name InfobloxDemoCenter-PortForward --parameters "localPortNumber=8787"
```

## 5. Check it worked

| Check | Expected |
|---|---|
| SE: `aws ssm start-session --target <id>` (no document) | AccessDeniedException |
| SE: `--document-name AWS-StartPortForwardingSession` | AccessDeniedException |
| SE: `--document-name InfobloxDemoCenter-PortForward` | "Waiting for connections"; the Demo Center opens |
| Administrator shell: `whoami` | `demo-admin` |
| `systemctl show -p User infoblox-demo-portal` | `User=infoblox-demo` |
| `sudo -u ssm-user docker ps` | permission denied on the Docker socket |
| `sudo -u ssm-user ls /var/lib/infoblox-nios-xaas-demo` | permission denied |
| `sudo docker inspect -f '{{.Config.User}}' infoblox-demo-<workspace>` | the uid:gid of `infoblox-demo` (`id infoblox-demo`) |

## Limits

- Root and the `docker` group on the controller can still read every workspace, container and API key held in memory. Keep administrator access to a small group.
- All containers share the controller's instance role through the host network. IAM tags are not a boundary between SEs.
- The administrator code is only as strong as keeping it private. With Verified Access, the SSO admin list replaces it.

## Roll back

```bash
sudo rm /etc/systemd/system/infoblox-demo-portal.service.d/service-account.conf /etc/systemd/system/infoblox-demo-expiry.service.d/service-account.conf
sudo systemctl stop infoblox-demo-portal
sudo usermod -aG docker ssm-user
sudo chown -R ssm-user:ssm-user /var/lib/infoblox-nios-xaas-demo /var/lib/infoblox-nios-xaas-demo-shared
sudo systemctl daemon-reload && sudo systemctl start infoblox-demo-portal
# then, as ssm-user in a new session: demo-workspace stop <workspace>; demo-workspace start <workspace>
```
