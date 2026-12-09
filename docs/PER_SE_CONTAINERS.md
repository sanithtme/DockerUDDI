# Per-SE container workspaces

This mode is designed for a shared SSM controller where Linux sessions all appear as `ssm-user`.

The SE types a workspace name such as `sanith` or `alice`. **This name is a workspace selector, not authentication.** AWS SSO/SSM remains the access control to the controller. Do not treat a typed name as proof of identity.

## Admin setup

Install Docker and allow the controlled launcher to manage only these demo containers. Build once:

```bash
docker build -t infoblox-nios-xaas-demo-backend-mvp:1.3.0 .
```

Create/open an SE runtime:

```bash
demo-workspace create sanith --customer "ACME Bank"
demo-workspace create alice --customer "Contoso"
```

Each SE gets a deterministic container name, persistent directory under `/var/lib/infoblox-nios-xaas-demo/users/<name>`, and unique localhost port. The launcher publishes only on `127.0.0.1`.

The container drops all Linux capabilities and adds only `NET_RAW` and `NET_BIND_SERVICE`. It does not use `--privileged`. The backend runs as a non-root uid, so it gets no effective capabilities itself. Only two binaries with file capabilities can use them: `dras` (DHCP, binds UDP 67) and `ibdemo-dnssend` (spoof-mode DNS; drops its capability after opening one raw socket). Do not grant `NET_ADMIN` or privileged mode.

## Isolation

Application state, locks, logs, reports and session-memory credentials are process/container separated. Cloud resources remain separated by `DeploymentId`, `Owner`, and ownership reconciliation. Customer/demo name is a label only.

## DHCP

Each deployment records its own NIOS-XaaS service/DHCP target. Synthetic clients must target that deployment's DHCP service. The launcher provides a deterministic per-workspace MAC prefix to reduce cross-demo client identity collisions. Sanith and Alice can therefore use different DHCP services/ranges concurrently.

## Security limitation

Because the SE workspace name is typed, a user with controller access could type another workspace name. This is operational isolation, not strong user authentication. For stronger isolation, bind the launcher to an authenticated web/SSO identity or restrict workspace creation/attachment through an admin service.
