# GUI-only SE workflow

## Administrator

Install Docker and the repository once, then start the localhost workspace portal:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
demo-portal --host 127.0.0.1 --port 8787   # registered by pip install -e . (also demo-workspace)
```

On the controller, run the portal as a service instead, so it survives logouts and reboots (once per controller; adjust `User=` and the paths in the file first):

```bash
sudo cp deploy/systemd/infoblox-demo-portal.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now infoblox-demo-portal
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/     # expect 200
```

After a code update: `git pull --ff-only`, `python -m pip install -e .`, `docker build -t infoblox-nios-xaas-demo-backend-mvp:1.3.0 .`, then `sudo systemctl restart infoblox-demo-portal`. Logs: `journalctl -u infoblox-demo-portal -n 50`.

Keep port 8787 private. SEs reach it through the approved AWS SSM port-forward workflow.

The portal automatically builds `infoblox-nios-xaas-demo-backend-mvp:1.3.0` from the repository if the image is not present.

## Sales engineer

No shell/Docker/deployment CLI commands are required after the portal is available.

1. Open the portal in the browser.
2. Enter SE / Workspace Name.
3. Enter Customer / Demo Name.
4. Enter Infoblox API Key.
5. Click **Create / Open Workspace & Validate**.
6. Review backend readiness results.
7. Use the single recommended GUI action: Deploy New, Resume, Generate Traffic, Cleanup, or resolve a displayed blocker.

## Isolation model

The typed workspace name is an isolation selector, not proof of identity. SSM controls who can reach the controller. Each workspace maps to:

- `infoblox-demo-<workspace>` container
- `/var/lib/infoblox-nios-xaas-demo/users/<workspace>` persistent state
- deterministic localhost-only container port
- deterministic DHCP MAC namespace
- independent in-memory Infoblox credential session
- independent deployment state, locks, logs and reports

Containers use `--cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE` and are not privileged. The backend process holds no capabilities; only the `dras` and `ibdemo-dnssend` helpers (file capabilities) can open UDP 67 or a raw socket.

## Backend API split

Host portal:

- `POST /api/workspaces/open`
- `GET /api/workspaces`
- `GET /api/workspaces/<name>/state`
- proxied workspace actions under `/api/workspaces/<name>/...`

Per-workspace container backend remains authoritative for credential validation, readiness, deployment/reconciliation, traffic and cleanup.
