# Publishing the Demo Center through AWS Verified Access with Okta

For the controller administrator. SEs then open `https://demo-center.<your-domain>`, sign in with Infoblox SSO (Okta), and use the Demo Center in the browser: no AWS CLI, SSM or PowerShell. The localhost/SSM workflow keeps working for administrators.

**Status:** the controller side is implemented and tested offline (`tests/test_sso.py`, tokens signed in the documented format). It has **not** been run against a real Verified Access instance or Okta. Every AWS and Okta step below creates or changes cloud or identity resources: do them through your normal approvals.

## How it works

```
Browser ──HTTPS──> Verified Access endpoint (demo-center.<your-domain>)
                     │  Okta sign-in, then the access policy, on every request
                     │  adds x-amzn-ava-user-context (ES384-signed JWT)
                     ▼
              controller private IP :8787 ──> demo-portal (verifies the signature on every request)
                                                └─> workspace containers on 127.0.0.1 (never published)
```

- The portal accepts only requests carrying an identity signed by **your** Verified Access instance (`signer` = its ARN), checked against AWS's public key (`https://public-keys.prod.verified-access.<region>.amazonaws.com/<kid>`). Anything else gets HTTP 401, including static files, and including requests that reach port 8787 directly from inside the VPC.
- A new workspace is bound to the signed-in user (Okta `sub`). Only that user, or an address listed in `INFOBLOX_DEMO_SSO_ADMINS`, can open it; an access code never opens a workspace another user owns. A workspace created before SSO is claimed by the first signed-in user who enters its access code.
- The workspace list shows only the user's own workspaces.
- The cross-site and DNS-rebinding checks stay on: requests with a Host or Origin outside `INFOBLOX_DEMO_WEB_ALLOWED_HOSTS` are refused.

What it does not change: all workspaces still share one Linux user, Docker, host networking and the controller's AWS role. This suits Infoblox staff, not mutually untrusted users. Infoblox API keys typed in step 2 travel over HTTPS to Verified Access, then to the controller inside AWS.

## 1. Okta (identity team)

Create an OIDC **Web** application for the Demo Center:

| Setting | Value |
|---|---|
| Sign-in redirect URI | `https://demo-center.<your-domain>/oauth2/idpresponse` (confirm the exact path in the AWS Verified Access guide for OIDC trust providers) |
| Grant type | Authorization code |
| Assignments | The SE group allowed to use the Demo Center |
| Scopes | `openid email profile` (add `groups` if you want group rules in the policy) |

Record the issuer, authorization, token and user-info endpoints, the client ID and the client secret. The client secret goes only into the Verified Access trust provider, never onto the controller.

## 2. AWS Verified Access (AWS account administrator)

In the VPC console, Verified Access, in the controller's region:

1. **Trust provider:** user trust, OIDC. Use the Okta values from step 1. Policy reference name: `okta`.
2. **Instance:** create one and attach the trust provider. Copy its ARN (`arn:aws:ec2:<region>:<account>:verified-access-instance/vai-...`).
3. **Group** with an access policy. Example (Cedar; check the context name against your trust provider's policy reference name):

   ```
   permit(principal, action, resource)
   when {
     context.okta.email_verified == true &&
     context.okta.email like "*@infoblox.com"
   };
   ```

4. **Certificate:** a public ACM certificate for `demo-center.<your-domain>` in the same region.
5. **Endpoint:**

   | Setting | Value |
   |---|---|
   | Type | Network interface |
   | Network interface | The controller's primary ENI |
   | Protocol / port | HTTP / 8787 |
   | Application domain | `demo-center.<your-domain>`, with the ACM certificate |
   | Security group | A new group for the endpoint |

   AWS recommends HTTPS from the endpoint to the application, because the user claims are not encrypted. The portal speaks HTTP; the hop stays inside AWS between the endpoint and the controller's private IP. Adding TLS on the controller is a separate decision.
6. **DNS:** a CNAME from `demo-center.<your-domain>` to the endpoint domain Verified Access shows.
7. **Controller security group:** allow TCP 8787 inbound **only** from the endpoint's security group. Do not open 8787 to any CIDR.

## 3. Controller (once)

```bash
cd /home/ssm-user/uddi-xaas/DockerUDDI
git pull --ff-only
source ~/.venvs/uddi-demo/bin/activate
python -m pip install -e ".[sso]"                 # adds PyJWT with cryptography
sudo mkdir -p /etc/infoblox-demo
sudo cp deploy/systemd/portal.env.example /etc/infoblox-demo/portal.env
sudo chmod 640 /etc/infoblox-demo/portal.env
sudoedit /etc/infoblox-demo/portal.env            # instance ARN, domain, private IP, email domain, admins
sudo cp deploy/systemd/infoblox-demo-portal.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart infoblox-demo-portal
journalctl -u infoblox-demo-portal -n 20          # expect: "Sign-in: AWS Verified Access (arn:...)"
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8787/api/health   # expect 401: no signed identity
```

The portal refuses to start when `INFOBLOX_DEMO_AUTH=verified-access` is set without a valid instance ARN or without the `sso` extra.

To go back to localhost-only: remove `/etc/infoblox-demo/portal.env` and restart the service.

## 4. Check it

1. Open `https://demo-center.<your-domain>` and sign in with Okta. The rail footer reads "Signed in as <you> through Infoblox SSO".
2. Create a test workspace. `demo-workspace list` on the controller shows `owner_email` for it.
3. Sign in as a second user: the first user's workspace is not listed, and opening it by name returns 403.
4. From another host in the VPC, `curl http://<controller-private-ip>:8787/` returns 401.
5. Record the results in `docs/LIVE_VALIDATION_CHECKLIST.md`.

## Administration

| Task | Command (controller) |
|---|---|
| Who owns which workspace | `demo-workspace list` (`owner_email`) |
| Hand a workspace to another SE | `demo-workspace clear-owner <workspace>`, then `demo-workspace issue-code <workspace>` and give the code to the new owner; their first open with it claims the workspace |
| Administrators who may open every workspace and get the administrator view (every readiness check, administrator-managed parameters) | `INFOBLOX_DEMO_SSO_ADMINS` in `/etc/infoblox-demo/portal.env`, then restart the service |
| Administrator view without SSO (localhost/SSM mode) | `demo-workspace admin-code` prints a code once; enter it under **Administrator** at the bottom of the left rail. `demo-workspace admin-code --remove` turns it off. Not used when SSO is on. |
| Logs | `journalctl -u infoblox-demo-portal` |
