# Frontend: NIOS-XaaS Demo Center

One browser UI, styled on the Infoblox green and black palette, guides an SE through the whole demo:

| Step | What it does | Backend call |
|------|--------------|--------------|
| 1 Install workspace | Browser equivalent of `install-demo.sh`: Infoblox realm (US / EU / Sydney / Stage, fixed per workspace), Docker check, isolated directory, image, container pinned to the realm, health, `demo setup` | `POST /api/workspaces/install` (portal) |
| 2 API key & access | Stores the key in backend memory, confirms the realm's portal, then probes NIOS-XaaS, DNS, DHCP/IPAM, Threat Defense, Asset Insights, TIDE and AWS read-only (redirects refused) | `POST /credentials`, `POST /readiness` |
| 3 Deployment parameters | Edits non-secret `config.yaml` keys. The realm selects the canonical portal URL; it is fixed when the installer pinned it and locked while a deployment is active, like the other footprint keys | `GET/POST /config` |
| 4 Provision NIOS-XaaS | Dry-run plan, Deploy new, Resume; six-phase live pipeline | `POST /run/deploy` |
| 5 Deployment status | Topology, tunnel/BGP telemetry, owned resources and portal. Cleanup is shown as disabled in this release (`cleanup_enabled: false`; the backend answers 409) | `GET /state`, `POST /run/status` |
| 6 Enable services | DNS/DHCP/TD toggles (applied by reconcile), demo zone, DHCP network, TIDE fetch, data prepare | `POST /run/zones`, `/run/ipam`, `/run/tide`, `/run/prepare` |
| 7 Generate traffic | DNS queries, Threat Defense scenarios, synthetic DHCP, full demo | `POST /run/dns`, `/run/td`, `/run/dhcp`, `/run/traffic` |

## Two servers, one UI

The UI reads `GET /api/health` and adapts:

- **`demo-portal`** (`workspace_web`, `mode: workspace-manager`): step 1 runs the installer, then every call is proxied to the selected workspace container under `/api/workspaces/<name>/...`.
- **`demo web`** (`demo_web`, `mode: workspace`): the page is already inside a workspace container, so step 1 is shown as complete and calls go straight to `/api/...`.

The backend stays authoritative for every gate (readiness before deploy, realm pinning and mismatch checks, ownership/reconciliation, cleanup availability, one job at a time, input validation). The browser only explains and asks.

## Editing

Edit files in `frontend/static/`, then copy them into both Python packages:

```bash
./scripts/sync_frontend.sh
```

There is no build step and no external CDN, so the page works on controllers without internet access. Brand colours are CSS tokens (`--ib-*`) at the top of `style.css`; replace them with the approved values from the Infoblox brand guidelines if they differ.

The servers bind to `127.0.0.1:8787` by default and are reached through AWS SSM port forwarding. Do not expose them directly through the EC2 security group.

## Offline preview

`frontend/preview/demo-center-preview.html` is a single-file preview of the UI for sharing and design review. It inlines `frontend/static` with a fake in-browser backend (`frontend/preview/preview_mock.js`) holding sample data, so it opens from disk with no server and never contacts AWS or the Infoblox Portal. A switcher in the sidebar selects scenarios (demo ready, deploy from scratch, saved plan, cleanup pending, portal install). The sample workspace is pinned to the EU realm and shows cleanup disabled, as in this release. Regenerate it after UI changes:

```bash
python scripts/build_preview.py
```
