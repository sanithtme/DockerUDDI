# DHCP demo: lease activity for the discovered devices

Goal: each discovered device (MAC + hostname from Asset Insights) goes through DISCOVER, REQUEST,
RENEW and RELEASE against your NIOS-X DHCP service, and you can show the leases from the terminal.

Legend: **[doc]** found in Infoblox docs/KBs/Jira; **[check]** not confirmed, verify first.

## Synthetic DHCP in the Demo Center (checked live on 2026-12-14)

`demo dhcp synthetic` and the DHCP stage of `demo traffic` send DHCP as generated clients, never as
Asset Insights devices, so they run even when discovery finds nothing. One run on the controller
(service 10.20.9.3, relay 10.10.1.123, scope 10.10.1.0/24, range .200-.220) gave a full DORA through `dras`
in 59 ms and a lease that appeared in the Portal a few minutes later.

* **Identities:** hostnames `dhcp-<short deployment id>-0001`..., MACs `<runtime prefix>:00:00:01`... The
  prefix is unique per runtime (shared registry), for example `02:97:09`.
* **Relay:** the controller's own address is giaddr (`dras -c`). The controller and the NIOS-XaaS service
  are on different networks joined by the VPN, so a broadcast DHCP client would not reach the server; a
  relayed request does, and the reply comes back to UDP 67 on the controller.
* **Before sending**, the run refuses with a named reason when `dras` is missing or lacks its file
  capabilities, when UDP 67 is already in use on the host, or when the relay is not a local address.
* **Per client** it reports one outcome: `dora-complete`, `no-offer`, `offer-no-ack`, `nak` or `failed`. A
  lease counts only when dras reports an ACK **and** writes the leased address to its lease file.
* **Totals:** clients, DISCOVER, OFFER, REQUEST, ACK, NAK, leases and failed, the same in the CLI and in
  the Demo Center traffic step.
* **Portal check:** each leased address is looked up with `dhcp/lease?_filter=address=="<ip>"` for up to
  `dhcp.lease_check_seconds` (180 s); the record must mention the client's MAC. Results: confirmed, not
  visible yet (leases have taken minutes), or check unavailable. Leases are not released.
* **IP space:** the deployment's IP space is named after the deployment ID. Older releases named it
  `demo-<ID>` (so `demo-demo-...`); a DHCP host stays tied to the first IP space it served, so if that older
  space exists **with the managed tag** it is used instead (`ipam.legacy_ip_spaces`). A space with the name
  but without the tag is never adopted.
* **API key:** surrounding whitespace is removed, a stray control character is refused (its position only
  is shown), and an unusual key shape adds a hint to 401/5xx errors. A badly pasted key made every portal
  endpoint answer HTTP 500, not 401.

```bash
demo dhcp synthetic --count 10 --dry-run     # clients and dras commands only
demo dhcp synthetic --count 10               # ensures the IP space/subnet/range, then DORA + portal check
demo dhcp synthetic --count 1 --lease-wait 0 # skip the portal check
demo ipam leases --mac <MAC>                 # read a lease back later
```

## What has to exist before a lease can be granted

1. A DHCP service running on the NIOS-X host (enabled in the portal) [doc].
2. An **IP space, subnet and range**, with the host assigned to serve the subnet [doc].
3. A **relay address (giaddr)** inside that subnet. `dras -c <ip>` sets it; the server picks the
   subnet from it and sends the OFFER back to it, so the VM must own it and the server must be able
   to reach it [doc]. In your VPC the VM's own address works.
4. **A DHCP client that can send relayed requests.** Either `dras` (Infoblox internal tool, in the NIOS
   Team support tools share) or the **built-in native client** (no extra install). With
   `dhcp.provider: auto` the tool uses `dras` if it is on PATH and the native client otherwise.

Step 2 is what `demo ipam` automates.

## The two DHCP clients

| | `dras` | native (built in) |
|---|---|---|
| Install | internal binary | nothing |
| Packets | relayed DISCOVER/REQUEST, `-c` sets giaddr | the same: `giaddr` = `dhcp.dra.relay_agent_ip`, unicast to the server |
| Needs root | yes (`sudo -n dras`) | yes, to bind UDP 67: run `sudo $(which demo) -c "$DEMO_CONFIG" dhcp ...` |
| Release | request then release | a real DHCPRELEASE for the known lease |
| Select with | `dhcp.provider: dra` | `dhcp.provider: native` (or `auto` when `dras` is absent) |

Both use the relay settings under `dhcp.dra` (`relay_agent_ip`, `relay_map`, `send_hostname`,
`lease_dir`). Native-only settings are under `dhcp.native` (`listen_port` 67, `timeout`, `retries`).

**Why root and port 67:** the server sends its reply to `giaddr` on UDP 67, so the client must listen
there. The relay address must be an address this host owns (your VM's own VPC address works), and
nothing else may be using UDP 67 (`sudo ss -ulpn | grep ':67 '`). In AWS the security group must allow
UDP 67 from the DHCP server to the VM and from the VM to the server.

```bash
sudo $(which demo) -c "$DEMO_CONFIG" dhcp request --asset <id>      # root is needed only for this command
sudo chown -R $USER state                            # root created files under state/dhcp
# NOTE: pass the config with -c. On Ubuntu, `sudo -E` is refused ("preserving the entire environment is
# not supported"), so root does NOT see DEMO_CONFIG and would silently fall back to config/config.yaml
# (the example copy that bootstrap.sh creates). Delete that file so a missing config is an error:
rm -f config/config.yaml
demo ipam leases --mac <asset-mac>
sudo tcpdump -n -i any 'udp port 67 or udp port 68' -vv   # if there is no reply: do packets leave/arrive?
```

The native client was tested against a stand-in DHCP server, not against NIOS-X; the first run on your
server is the real test.

## Automating the network (step 2)

```bash
demo ipam hosts                 # copy the DHCP host id (dhcp/host/<id>) into ipam.dhcp_host
demo ipam apply --dry-run       # plan: IP space, subnet, range, assignment
demo ipam apply                 # create them (idempotent), tagged ManagedBy=asset-insights-ddi-demo
demo ipam status                # exists? ours? which host serves it? ranges?
```

Config (`config/config.example.yaml`, section 6): `ipam.dhcp_host`, `ipam.ip_space`,
`ipam.create_ip_space`, and the `subnets` list. The DHCP config takes about a minute to reach the host
(`ipam.wait_seconds`), so wait before requesting leases. `run-demo` does it for you when
`ipam.enabled: true`.

### Rules the tool enforces (from the docs)

* **One IP space per DHCP host** [doc, observed]. The first subnet you assign fixes the space; later ones
  must use the same. If your host already serves a space, set `ipam.ip_space` to its name and
  `create_ip_space: false` (or list it in `ipam.legacy_ip_spaces` when it is this deployment's own, tagged
  space), or the API rejects the assignment: "'Subnet' belongs to ip_space: 'A' while this onPrem host ...
  is assigned to ip_space: 'B'". The tool shows that message, explains it, and changes nothing.
* **NIOS-federated IP spaces ignore `dhcp_host`** [doc, UDDIST-3407]. The tool refuses them up front,
  and if the API accepts a subnet without recording the host it removes the subnet and says why.
* **The range inherits the serving host from its subnet**, so only the subnet carries `dhcp_host`.
* **Private subnets only**, no larger than /16, ranges inside the subnet and at most 4096 addresses.
* **Only tagged objects are touched.** An existing subnet/range without the tag is never modified;
  `destroy` refuses a subnet that contains ranges it did not create.

## Generating the leases

```bash
demo dhcp request --asset <id> --dry-run         # prints the exact dras command
sudo dras -i <dhcp-server> -a <asset-mac> -c <relay-ip> -v    # once by hand to see DORA
demo dhcp request --asset <id>
demo dhcp renew   --asset <id>
demo dhcp release --asset <id>
demo dhcp request --all --limit 5
```

Config: `dhcp.server`, `dhcp.dra.relay_agent_ip`, `dhcp.dra.use_sudo`. The tool sends the asset's MAC
and its hostname as option 12; leases come from the range, so the address is **not** the asset's own IP
unless you also create a fixed address for that MAC (see "Next").

## Proving it without the GUI

| Proof | Command | Look for |
|---|---|---|
| Protocol | `sudo dras -i <srv> -a <mac> -c <relay> -v` | OFFER with `yiaddr`, then ACK, and the server id |
| API | `demo ipam leases --mac <mac>` | the lease record for that device (field names are not verified, `--json` shows everything) |
| Server log | on the NIOS-X host: `sudo journalctl -u kea-dhcp4.service --no-pager \| grep -i <mac>` | the create/delete events [check the exact wording] |

`demo ipam leases` reads `GET /api/ddi/v1/dhcp/lease` [doc]. `--mac` is a case-insensitive substring
match over the record, because the lease field names are not documented in what I could find.

## Known issues to check against your release

* **Leases appear in the portal after a delay.** Observed 2026-12-14: right after the ACK, `dhcp/lease`
  had no record; a few minutes later the Portal showed the lease. The run waits up to
  `dhcp.lease_check_seconds` and reports the rest as "not visible yet" rather than failed.
* **Relayed leases not visible in the portal** (Jira DDIDHCP-3582, P1, NIOS-X as a Service, Sydney
  realm): a completed DORA through a relay produced no lease in the portal or `dhcp/lease`. Marked Done
  for 27.1; a related test ticket is still open. If `ipam leases` comes back empty after a successful
  `dras` run, this is the first thing to suspect.
* **Relay-hex fixed addresses stall the host's DHCP config push** (UDDIST-3508, open): do not create
  fixed addresses with `match_type: relay_hex` on the demo host.

## Next (not built)

* **Reservations per asset**: a fixed address matched by the asset's MAC, so the lease equals the
  asset's IP. The documented example only covers `match_type: relay_hex`; the MAC variant's field
  values need to be confirmed before it can be automated.
* **DHCP to DNS**: `dras -F <domain>:S1:O1:E1:N1` sends option 81 asking the server to update DNS.
  Needs DDNS configured on the space and zone; not verified here.

## Cleaning up

```bash
demo ipam destroy --yes      # ranges, subnets, and the IP space if this tool created it and it is empty
```
