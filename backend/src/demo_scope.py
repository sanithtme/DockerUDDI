"""This deployment's DNS zones and DHCP scope: derivation and validation shared by the engine (unified_demo, which
writes telemetry.config.yaml) and the Demo Center (demo_web, which validates step 2 before saving).

- One default zone, '<short id>.acmesystems.com' (was '<short id>.demo.internal' until 2026-12-21), plus up to MAX_EXTRA_ZONES extra zones the SE names. Every zone gets
  the deployment's short ID as its first label (corp.internal -> a1b2c3.corp.internal), so two deployments in one
  tenant never share a zone, and a POC tenant's own 'corp.internal' is never adopted or changed.
- One DHCP scope (the subnet containing the relay, which the DHCP server needs), its default range, plus up to
  MAX_EXTRA_RANGES extra ranges inside the same scope. Separate subnets would need extra relay addresses.
"""
from __future__ import annotations

import ipaddress
import re
import socket

MAX_EXTRA_ZONES = 4
MAX_EXTRA_RANGES = 4
MAX_RANGE_ADDRESSES = 254
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
DEFAULT_ZONE = "acmesystems.com"
LEGACY_DEFAULT_ZONE = "demo.internal"   # the default before 2026-12-21; a config still naming it gets DEFAULT_ZONE
# Zone suffixes the zone manager accepts. DEFAULT_ZONE is a public-looking name, added deliberately: each deployment's
# zone is '<short id>.acmesystems.com', served only by that deployment's own NIOS-XaaS DNS host, which only the demo
# traffic queries. Nothing else resolves through it.
ALLOWED_ZONE_SUFFIXES = [".internal.", ".test.", ".example.", ".invalid.", ".localhost.", ".home.arpa.", "." + DEFAULT_ZONE + "."]
DEMO_RECORDS = [
    {"name": "host1", "type": "A", "rdata": {"address": "10.99.0.10"}, "ttl": 300},
    {"name": "host2", "type": "A", "rdata": {"address": "10.99.0.11"}, "ttl": 300},
]


def local_ipv4() -> str:
    """This runtime's own IPv4 address (no packets are sent by connect() for UDP; it only selects the route)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _items(raw) -> list:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [x for x in re.split(r"[\s,;]+", raw.strip()) if x]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    raise ValueError("must be a list or comma-separated text")


def parse_zone_names(raw) -> list[str]:
    """Extra zone names ('corp.internal, lab.internal'): lower case, at least two labels, no duplicates, not the default
    zone, at most MAX_EXTRA_ZONES. Raises ValueError with a message for the SE."""
    out: list[str] = []
    for x in _items(raw):
        name = str(x).strip().lower().rstrip(".")
        labels = name.split(".")
        if len(labels) < 2 or len(name) > 200 or not all(_LABEL.match(lb) for lb in labels):
            raise ValueError(f"'{x}' is not a DNS zone name such as corp.internal")
        if name == DEFAULT_ZONE:
            raise ValueError(f"{DEFAULT_ZONE} is the default zone and is always created")
        if name in out:
            raise ValueError(f"zone {name} is listed twice")
        out.append(name)
    if len(out) > MAX_EXTRA_ZONES:
        raise ValueError(f"at most {MAX_EXTRA_ZONES} extra zones")
    return out


def parse_ranges(raw) -> list[dict]:
    """Extra DHCP ranges ('10.10.1.150-10.10.1.160, ...' or [{'start','end'}]): ordered IPv4 pairs of at most
    MAX_RANGE_ADDRESSES addresses, at most MAX_EXTRA_RANGES. Whether they fit the scope is checked by fit_ranges()."""
    out: list[dict] = []
    for x in _items(raw):
        if isinstance(x, dict):
            a, b = x.get("start"), x.get("end")
        else:
            a, _, b = str(x).partition("-")
        try:
            lo, hi = ipaddress.IPv4Address(str(a).strip()), ipaddress.IPv4Address(str(b).strip())
        except ValueError:
            raise ValueError(f"'{x}' is not a range such as 10.10.1.150-10.10.1.160") from None
        if int(hi) < int(lo):
            raise ValueError(f"range {lo}-{hi}: the start is after the end")
        if int(hi) - int(lo) + 1 > MAX_RANGE_ADDRESSES:
            raise ValueError(f"range {lo}-{hi} is larger than {MAX_RANGE_ADDRESSES} addresses")
        out.append({"start": str(lo), "end": str(hi)})
    if len(out) > MAX_EXTRA_RANGES:
        raise ValueError(f"at most {MAX_EXTRA_RANGES} extra DHCP ranges")
    return out


def range_text(ranges) -> str:
    return ", ".join(f"{r['start']}-{r['end']}" for r in ranges or [] if isinstance(r, dict))


def dhcp_scope(dhcp: dict, relay: str, client_subnet: str | None) -> dict:
    """The DHCP demo scope. The server answers only for a subnet that contains the relay address (giaddr), so the
    scope is derived from the relay: the shared client subnet when the relay is in it, else the relay's /24.
    A scope set by the administrator is kept only when it contains the relay. Range: 21 addresses near the top
    of the subnet (.200-.220 in a /24). Each deployment has its own IP space and DHCP host, so SEs never collide."""
    ip = ipaddress.ip_address(relay)
    try:
        conf = ipaddress.ip_network(f"{dhcp.get('subnet')}/{int(dhcp.get('cidr', 24))}", strict=False) if dhcp.get("subnet") else None
    except ValueError:
        conf = None
    if conf and ip in conf and dhcp.get("range_start") and dhcp.get("range_end"):
        return {"subnet": str(conf.network_address), "cidr": conf.prefixlen, "range_start": dhcp["range_start"],
                "range_end": dhcp["range_end"], "derived": False}
    net = None
    if client_subnet:
        try:
            cs = ipaddress.ip_network(client_subnet, strict=False)
            net = cs if ip in cs else None
        except ValueError:
            net = None
    net = net or ipaddress.ip_network(f"{relay}/24", strict=False)
    first, last = int(net.network_address) + 4, int(net.broadcast_address) - 1      # AWS reserves .0-.3 and the top
    start = max(first, int(net.broadcast_address) - 55)
    end = min(last, start + 20)
    if int(ip) in range(start, end + 1):                                            # never hand out the relay itself
        start, end = int(ip) + 1, min(last, int(ip) + 21)
    return {"subnet": str(net.network_address), "cidr": net.prefixlen, "range_start": str(ipaddress.ip_address(start)),
            "range_end": str(ipaddress.ip_address(end)), "derived": True}


def fit_ranges(scope: dict, relay: str, extra: list[dict]) -> tuple[list[dict], list[str]]:
    """The scope's ranges: its default range first, then each extra range that sits inside the usable part of the
    scope (AWS reserves the first four and the last address), does not contain the relay and overlaps no other
    range. Returns (ranges, problems); a range with a problem is left out."""
    net = ipaddress.ip_network(f"{scope['subnet']}/{scope['cidr']}", strict=False)
    lo_ok, hi_ok = int(net.network_address) + 4, int(net.broadcast_address) - 1
    relay_i = int(ipaddress.ip_address(relay))
    taken = [(int(ipaddress.ip_address(scope["range_start"])), int(ipaddress.ip_address(scope["range_end"])))]
    out = [{"start": scope["range_start"], "end": scope["range_end"], "name": "demo-range"}]
    problems: list[str] = []
    for r in extra:
        a, b = int(ipaddress.ip_address(r["start"])), int(ipaddress.ip_address(r["end"]))
        label = f"{r['start']}-{r['end']}"
        if a < lo_ok or b > hi_ok:
            problems.append(f"DHCP range {label} is outside the usable part of the scope {net} "
                            f"({ipaddress.ip_address(lo_ok)}-{ipaddress.ip_address(hi_ok)})")
        elif a <= relay_i <= b:
            problems.append(f"DHCP range {label} contains the relay address {relay}")
        elif any(a <= y and x <= b for x, y in taken):
            problems.append(f"DHCP range {label} overlaps another range of this scope")
        else:
            taken.append((a, b))
            out.append({"start": r["start"], "end": r["end"], "name": f"demo-range-{len(out) + 1}"})
    return out, problems


def zone_entries(base_zones: list, extra_names: list[str]) -> list:
    """The configured zones (default: acmesystems.com with two demo records) plus each extra zone with the same two
    demo records. deployment_zones() then prefixes every zone with the deployment's short ID. A configured zone still
    named after the old default (demo.internal) gets the current default name."""
    zones = [dict(z) for z in base_zones]
    for z in zones:
        if str(z.get("fqdn", "")).rstrip(".").lower() == LEGACY_DEFAULT_ZONE:
            z["fqdn"] = DEFAULT_ZONE + "."
    have = {str(z.get("fqdn", "")).rstrip(".").lower() for z in zones}
    for name in extra_names:
        if name not in have:
            zones.append({"fqdn": name + ".", "comment": "extra demo zone (step 2)", "records": [dict(r) for r in DEMO_RECORDS]})
    return zones
