"""DHCP activity generator.

``DHCPProvider`` is the abstraction. Two implementations ship:

* ``DRADHCPProvider`` wraps the Infoblox ``dras`` DHCP Relay Agent Simulator and ONLY uses
  invocations documented in internal material (see docs/verified-sources.md):

      request  : dras -i <server> -a <mac> [-c <relay>] [-O 12:<hex hostname>] -o <leasefile> -v
      discover : dras -i <server> -a <mac> [-c <relay>] -p            (-p ends after DHCPOFFER)
      renew    : dras -i <server> -f <leasefile> -w renew -v          (lease file: "<MAC> <IP>")
      release  : dras -i <server> -a <mac> [-c <relay>] -r            (-r = release after ACK)

* ``MockDHCPProvider`` is an in-memory lease table for local development and CI.

Known limits (documented, not hidden)
-------------------------------------
* ``release`` is documented only as "send release after ACK received", so a release is
  performed as request-then-release. A standalone release of a pre-existing lease is a TODO
  until verified with the tool owners.
* ``dras`` normally needs root (documented examples use sudo); ``use_sudo`` uses ``sudo -n``.
* dras requests a lease for the asset's *MAC*. The IP the server hands out only equals the
  third-party asset IP if the demo tenant has a matching fixed address / reservation for that
  MAC. The lease actually granted is recorded and reported.
* Success is never inferred from the exit code alone: a request succeeds only when dras reports at
  least one ACK and its lease file names the leased address (observed format 2026-12-14:
  '<MAC> <yiaddr> <hostname|-> <server id> GIADDR:<relay> OPT:51:<hex> CTIME:<epoch> ...').
* Each client gets an ``outcome``: dora-complete, no-offer, offer-no-ack, nak, failed or dry-run.
  ``verify_leases`` then looks each leased address up in the portal (confirmed / pending / unavailable).
"""
from __future__ import annotations

import errno
import ipaddress
import json
import logging
import re
import shutil
import socket
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from demo_core.config import Config, DraConfig, NativeDhcpConfig
from demo_core.errors import ConfigError, ProviderError
from demo_core.models import Asset, utcnow_iso

from . import dhcpwire as W

log = logging.getLogger(__name__)

OPERATIONS = ("discover", "request", "renew", "release")


@dataclass
class DHCPResult:
    asset_id: str
    operation: str
    ok: bool
    mac: str | None = None
    ip: str | None = None
    message: str = ""
    command: list[str] = field(default_factory=list)
    returncode: int | None = None
    output_excerpt: str = ""
    dry_run: bool = False
    timestamp: str = field(default_factory=utcnow_iso)
    # DORA message counts for this client: discover/request sent, offer/ack/nak received (empty when unknown).
    dora: dict[str, int] = field(default_factory=dict)
    outcome: str = ""          # see outcome_for()
    lease_check: str = ""      # confirmed | pending | unavailable | '' (not checked)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class DHCPProvider(ABC):
    """Abstract DHCP lifecycle provider."""

    name = "abstract"

    @abstractmethod
    def discover(self, asset: Asset) -> DHCPResult: ...

    @abstractmethod
    def request(self, asset: Asset) -> DHCPResult: ...

    @abstractmethod
    def renew(self, asset: Asset) -> DHCPResult: ...

    @abstractmethod
    def release(self, asset: Asset) -> DHCPResult: ...

    def perform(self, operation: str, asset: Asset) -> DHCPResult:
        if operation not in OPERATIONS:
            raise ConfigError(f"unknown DHCP operation {operation!r}; use one of {OPERATIONS}")
        if not asset.dhcp_eligible:
            return DHCPResult(asset.asset_id, operation, False, message="skipped: no validated MAC", outcome="skipped")
        res = getattr(self, operation)(asset)
        res.outcome = res.outcome or outcome_for(res)
        return res


def outcome_for(res: DHCPResult) -> str:
    """Where the exchange ended, from the counted messages (never from the exit code alone)."""
    if res.dry_run:
        return "dry-run"
    d = res.dora
    if d.get("nak"):
        return "nak"
    if d.get("ack"):
        if not res.ok:
            return "failed"            # e.g. ACK counted but no leased address recorded
        return "dora-complete" if res.operation == "request" else "ack"
    if d.get("offer") and res.operation == "discover" and res.ok:
        return "offer"
    if d.get("offer"):
        return "offer-no-ack"
    if d.get("discover") or "no replies" in res.message:
        return "no-offer"
    return "ok" if res.ok else "failed"    # e.g. a RELEASE, which has no reply to count


# --------------------------------------------------------------------------- mock
class MockDHCPProvider(DHCPProvider):
    """In-memory lease table. Mirrors the *semantics* of the real operations."""

    name = "mock"

    def __init__(self, pool_prefix: str = "10.20.30.", pool_start: int = 100,
                 state_path: str | Path | None = None):
        """``state_path`` persists leases across CLI invocations (renew needs a prior request)."""
        self._state_path = Path(state_path) if state_path else None
        self._leases: dict[str, str] = {}
        self._pool_prefix, self._next = pool_prefix, pool_start
        self._lock = threading.Lock()
        self.calls: list[tuple[str, str]] = []
        if self._state_path and self._state_path.exists():
            try:
                data = json.loads(self._state_path.read_text())
                self._leases, self._next = data["leases"], data["next"]
            except (OSError, ValueError, KeyError):
                pass

    def _persist(self) -> None:
        if self._state_path:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps({"leases": self._leases, "next": self._next}))

    def _record(self, op: str, asset: Asset) -> None:
        self.calls.append((op, asset.asset_id))

    def discover(self, asset: Asset) -> DHCPResult:
        self._record("discover", asset)
        return DHCPResult(asset.asset_id, "discover", True, asset.mac, message="mock OFFER", dora={"discover": 1, "offer": 1})

    def request(self, asset: Asset) -> DHCPResult:
        self._record("request", asset)
        with self._lock:
            ip = self._leases.get(asset.mac or "")
            if ip is None:
                ip = asset.ip if asset.ipv4 else f"{self._pool_prefix}{self._next}"
                self._next += 1
                self._leases[asset.mac or ""] = ip
                self._persist()
        return DHCPResult(asset.asset_id, "request", True, asset.mac, ip, "mock ACK",
                          dora={"discover": 1, "offer": 1, "request": 1, "ack": 1})

    def renew(self, asset: Asset) -> DHCPResult:
        self._record("renew", asset)
        with self._lock:
            ip = self._leases.get(asset.mac or "")
        if ip is None:
            return DHCPResult(asset.asset_id, "renew", False, asset.mac, message="mock NAK: no lease")
        return DHCPResult(asset.asset_id, "renew", True, asset.mac, ip, "mock ACK (renewed)", dora={"request": 1, "ack": 1})

    def release(self, asset: Asset) -> DHCPResult:
        self._record("release", asset)
        with self._lock:
            ip = self._leases.pop(asset.mac or "", None)
            self._persist()
        if ip is None:
            return DHCPResult(asset.asset_id, "release", False, asset.mac, message="no lease to release")
        return DHCPResult(asset.asset_id, "release", True, asset.mac, ip, "mock released")


# --------------------------------------------------------------------------- dras
Runner = Callable[[list[str], float], "subprocess.CompletedProcess[str]"]


def _default_runner(cmd: list[str], timeout: float) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


_ACKS = re.compile(r"acks?\s+received\D*(\d+)", re.IGNORECASE)
# dras prints per-run counters such as "Discoveries sent: 1", "Offers Received: 1", "Acks Received: 1".
_DORA = {k: re.compile(rx, re.IGNORECASE) for k, rx in (
    ("discover", r"discover(?:ies|y)?\s+sent\D*(\d+)"), ("offer", r"offers?\s+received\D*(\d+)"),
    ("request", r"requests?\s+sent\D*(\d+)"), ("ack", r"acks?\s+received\D*(\d+)"), ("nak", r"naks?\s+received\D*(\d+)"))}


def relay_for(asset: Asset, cfg: DraConfig) -> str | None:
    """giaddr for an asset: a matching ``relay_map`` entry wins, else ``relay_agent_ip``."""
    if asset.ipv4:
        for entry in cfg.relay_map:
            if ipaddress.ip_address(asset.ipv4) in ipaddress.ip_network(entry["cidr"], strict=False):
                return entry["relay"]
    return cfg.relay_agent_ip


class DRADHCPProvider(DHCPProvider):
    name = "dra"

    def __init__(self, server: str, cfg: DraConfig, port: int = 67, dry_run: bool = False,
                 runner: Runner = _default_runner):
        try:
            ipaddress.ip_address(server)
        except ValueError:
            raise ConfigError(f"dhcp.server {server!r} is not an IP address") from None
        self.server, self.cfg, self.port = server, cfg, port
        self.dry_run, self._runner = dry_run, runner
        self.lease_dir = Path(cfg.lease_dir)
        self._state_file = self.lease_dir / "leases.json"
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ helpers
    def check_binaries(self) -> list[str]:
        """Return a list of problems (empty = OK)."""
        problems = []
        for b in {self.cfg.binary, self.cfg.renew_binary}:
            if shutil.which(b) is None:
                problems.append(f"'{b}' not found on PATH (see docs: dras install within the lab)")
        if self.cfg.use_sudo and shutil.which("sudo") is None:
            problems.append("dhcp.dra.use_sudo is true but 'sudo' is not installed")
        return problems

    def _relay_for(self, asset: Asset) -> str | None:
        return relay_for(asset, self.cfg)

    def _argv(self, binary: str) -> list[str]:
        argv = (["sudo", "-n"] if self.cfg.use_sudo else []) + [binary, "-i", self.server]
        if self.port != 67:
            argv += ["-P", str(self.port)]
        return argv

    def _lease_file(self, asset: Asset) -> Path:
        return self.lease_dir / f"{asset.asset_id}.lease"

    def _load_state(self) -> dict[str, Any]:
        try:
            return json.loads(self._state_file.read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_lease(self, asset: Asset, ip: str | None) -> None:
        with self._lock:
            state = self._load_state()
            if ip:
                state[asset.asset_id] = {"mac": asset.mac, "ip": ip, "updated": utcnow_iso()}
            else:
                state.pop(asset.asset_id, None)
            self.lease_dir.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps(state, indent=2, sort_keys=True))

    def _known_ip(self, asset: Asset) -> str | None:
        rec = self._load_state().get(asset.asset_id)
        return (rec or {}).get("ip") or asset.ipv4

    @staticmethod
    def _parse_lease_file(path: Path) -> str | None:
        """Lease files are '<MAC> <IP> [hostname]' per line (format from internal tool docs)."""
        try:
            for line in path.read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return str(ipaddress.ip_address(parts[1]))
                    except ValueError:
                        continue
        except OSError:
            pass
        return None

    def _exec(self, asset: Asset, op: str, cmd: list[str]) -> tuple[DHCPResult, str]:
        base = DHCPResult(asset.asset_id, op, False, mac=asset.mac, command=cmd, dry_run=self.dry_run)
        if self.dry_run:
            base.ok, base.message = True, "dry-run: command not executed"
            return base, ""
        try:
            proc = self._runner(cmd, self.cfg.timeout)
        except FileNotFoundError:
            base.message = f"{cmd[0] if cmd[0] != 'sudo' else cmd[2]} not found"
            return base, ""
        except subprocess.TimeoutExpired:
            base.message = f"timed out after {self.cfg.timeout:.0f}s"
            return base, ""
        out = (proc.stdout or "") + (proc.stderr or "")
        base.returncode = proc.returncode
        base.output_excerpt = out.strip()[-600:]
        low = out.lower()
        acks = _ACKS.search(out)
        base.dora = {k: int(m.group(1)) for k, rx in _DORA.items() if (m := rx.search(out))}
        if "no replies received" in low:   # dras also exits 1 here; the reason is more useful than the code
            base.message = "no replies received from DHCP server"
        elif "must be run as root" in low:
            base.message = (f"exit code {proc.returncode}: dras has no permission for UDP {self.port} / raw sockets "
                            f"({out.strip().splitlines()[-1].strip()}). Check: getcap $(which {self.cfg.binary}) shows "
                            "cap_net_bind_service,cap_net_raw=ep, and the container keeps NET_BIND_SERVICE/NET_RAW.")
        elif proc.returncode != 0:
            base.message = f"exit code {proc.returncode}"
            if "password is required" in low or "a terminal is required" in low:
                base.message += " (sudo needs a password: configure passwordless sudo for dras)"
        elif base.dora.get("nak"):
            base.message = "server sent NAK (range exhausted, or the address is reserved for another client?)"
        elif op == "discover":
            if base.dora.get("offer", 0) == 0 and "offer" in base.dora:
                base.message = "no OFFER received"
            else:
                base.ok, base.message = True, "ok"
        elif acks is None:
            base.message = f"dras finished without an ACK count in its output: {op} not confirmed"
        elif int(acks.group(1)) == 0:
            base.message = "OFFER received but no ACK" if base.dora.get("offer") else "no OFFER received"
        else:
            base.ok, base.message = True, "ok"
        return base, out

    def _common(self, asset: Asset, binary: str) -> list[str]:
        cmd = self._argv(binary) + ["-a", asset.mac or ""]
        relay = self._relay_for(asset)
        if relay:
            cmd += ["-c", relay]
        if self.cfg.interface and binary.endswith("raw"):
            cmd += ["-I", self.cfg.interface]
        return cmd

    # ------------------------------------------------------------------ operations
    def discover(self, asset: Asset) -> DHCPResult:
        cmd = self._common(asset, self.cfg.binary) + ["-p"] + self.cfg.extra_args
        if self.cfg.verbose:
            cmd.append("-v")
        res, _ = self._exec(asset, "discover", cmd)
        return res

    def request(self, asset: Asset) -> DHCPResult:
        lease_file = self._lease_file(asset)
        cmd = self._common(asset, self.cfg.binary)
        if self.cfg.send_hostname and asset.hostname and asset.hostname.isascii() and len(asset.hostname) <= 63:
            cmd += ["-O", f"12:{asset.hostname.encode().hex()}"]  # option 12, documented form
        want = preferred_address(asset)
        if want:   # option 50 in DISCOVER only (vendored dras patch); REQUEST carries the offered address as usual
            cmd += ["-O", f"50:{ipaddress.IPv4Address(want).packed.hex()}"]
        cmd += ["-o", str(lease_file)] + self.cfg.extra_args
        if self.cfg.verbose:
            cmd.append("-v")
        if not self.dry_run:
            self.lease_dir.mkdir(parents=True, exist_ok=True)
            lease_file.unlink(missing_ok=True)
        res, _ = self._exec(asset, "request", cmd)
        if res.ok and not self.dry_run:
            res.ip = self._parse_lease_file(lease_file)
            if res.ip:
                self._save_lease(asset, res.ip)
                res.message = f"ACK {res.ip}"
            else:   # an ACK without a recorded address is not a confirmed lease
                res.ok, res.message = False, "ACK counted but dras wrote no leased address: lease not confirmed"
        return res

    def renew(self, asset: Asset) -> DHCPResult:
        ip = self._known_ip(asset)
        if not ip:
            return DHCPResult(asset.asset_id, "renew", False, asset.mac,
                              message="no known lease IP: run 'dhcp request' first or discover an IPv4")
        lease_file = self._lease_file(asset)
        if not self.dry_run:
            self.lease_dir.mkdir(parents=True, exist_ok=True)
            lease_file.write_text(f"{asset.mac} {ip}\n")  # documented '<MAC> <IP>' format
        cmd = self._argv(self.cfg.renew_binary) + ["-f", str(lease_file), "-w"] + self.cfg.extra_args  # -w takes no value
        if self.cfg.verbose:
            cmd.append("-v")
        res, _ = self._exec(asset, "renew", cmd)
        res.ip = ip
        return res

    def release(self, asset: Asset) -> DHCPResult:
        cmd = self._common(asset, self.cfg.binary) + ["-r"] + self.cfg.extra_args
        if self.cfg.verbose:
            cmd.append("-v")
        res, _ = self._exec(asset, "release", cmd)
        if res.ok and not self.dry_run:
            self._save_lease(asset, None)
        res.message += " (request-then-release; standalone release is a TODO, see module docs)" \
            if res.ok else ""
        return res


# --------------------------------------------------------------------------- native client
class NativeDHCPProvider(DHCPProvider):
    """Built-in relay-style DHCP client: DISCOVER/OFFER/REQUEST/ACK, renew, release.

    Behaves like ``dras -c <relay>``: giaddr is the relay address, packets are unicast to the DHCP
    server, and the server replies to giaddr on UDP 67. So the relay address must be one this host
    owns, UDP 67 must be free here, and binding it needs root (``sudo $(which demo) -c \"$DEMO_CONFIG\" ...``).
    """

    name = "native"

    def __init__(self, server: str, dra: DraConfig, native: NativeDhcpConfig, port: int = 67,
                 dry_run: bool = False):
        try:
            ipaddress.ip_address(server)
        except ValueError:
            raise ConfigError(f"dhcp.server {server!r} is not an IP address") from None
        self.server, self.dra, self.native, self.port, self.dry_run = server, dra, native, port, dry_run
        self.lease_dir = Path(dra.lease_dir)
        self._state_file = self.lease_dir / "native-leases.json"
        self._lock = threading.Lock()

    # -- lease state
    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self._state_file.read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self, asset: Asset, lease: dict[str, Any] | None) -> None:
        with self._lock:
            state = self._load()
            if lease:
                state[asset.asset_id] = {"mac": asset.mac, **lease, "updated": utcnow_iso()}
            else:
                state.pop(asset.asset_id, None)
            self.lease_dir.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps(state, indent=2, sort_keys=True))

    def _known(self, asset: Asset) -> dict[str, Any] | None:
        rec = self._load().get(asset.asset_id)
        if rec and rec.get("ip"):
            return rec
        return {"ip": asset.ipv4, "server_id": self.server} if asset.ipv4 else None

    # -- transport
    def _relay(self, asset: Asset) -> str:
        relay = relay_for(asset, self.dra)
        if not relay:
            raise ConfigError("dhcp.dra.relay_agent_ip is required (it is the giaddr that selects the "
                              "subnet). Use an address inside your DHCP subnet that this host owns.")
        return relay

    def _hostname(self, asset: Asset) -> str | None:
        h = asset.hostname
        return h if (self.dra.send_hostname and h and h.isascii() and len(h) <= 63) else None

    def _open(self, relay: str) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((relay, self.native.listen_port))
        except OSError as exc:
            sock.close()
            if exc.errno in (errno.EACCES, errno.EPERM):
                raise _Fail(f"binding UDP port {self.native.listen_port} needs root. Run: "
                            "sudo $(which demo) -c \"$DEMO_CONFIG\" dhcp ... (then: sudo chown -R $USER state)") from None
            if exc.errno == errno.EADDRINUSE:
                raise _Fail(f"UDP port {self.native.listen_port} is already in use on this host (another "
                            "DHCP server/relay/client?). Check: sudo ss -ulpn | grep ':67 '") from None
            if exc.errno == errno.EADDRNOTAVAIL:
                raise _Fail(f"relay address {relay} is not an address this host owns. giaddr must be a "
                            "local address, e.g. the VM's own VPC address.") from None
            raise _Fail(f"cannot bind {relay}:{self.native.listen_port}: {exc}") from None
        return sock

    def _exchange(self, sock: socket.socket, pkt: bytes, xid: int, mac: str, want: set[int]
                  ) -> W.Packet | None:
        """Send ``pkt`` (retrying) and return the first reply of a wanted type for this xid/MAC."""
        for _ in range(self.native.retries):
            sock.sendto(pkt, (self.server, self.port))
            deadline = time.monotonic() + self.native.timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                sock.settimeout(left)
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    break
                try:
                    reply = W.parse_packet(data)
                except ValueError:
                    continue
                if reply.xid == xid and reply.mac == mac and reply.op == W.BOOTREPLY and \
                        reply.msg_type in want:
                    return reply
        return None

    def _run(self, asset: Asset, op: str, body) -> DHCPResult:
        base = DHCPResult(asset.asset_id, op, False, mac=asset.mac)
        try:
            relay = self._relay(asset)
        except ConfigError as exc:
            base.message = str(exc)
            return base
        base.command = [f"native-dhcp {op}", f"server={self.server}:{self.port}", f"giaddr={relay}",
                        f"chaddr={asset.mac}", f"hostname={self._hostname(asset) or '-'}"]
        if self.dry_run:
            base.dry_run, base.ok, base.message = True, True, "dry-run: nothing sent"
            return base
        try:
            sock = self._open(relay)
        except _Fail as exc:
            base.message = str(exc)
            return base
        try:
            body(sock, relay, base)
        except _Fail as exc:
            base.message = str(exc)
        finally:
            sock.close()
        return base

    # -- operations
    def _discover(self, sock, relay: str, asset: Asset) -> tuple[W.Packet | None, int]:
        xid = W.new_xid()
        pkt = W.build_packet(W.DISCOVER, asset.mac or "", xid, giaddr=relay, hostname=self._hostname(asset),
                             requested_ip=preferred_address(asset))
        return self._exchange(sock, pkt, xid, asset.mac or "", {W.OFFER}), xid

    def discover(self, asset: Asset) -> DHCPResult:
        def body(sock, relay, res):
            res.dora = {"discover": 1}
            offer, _ = self._discover(sock, relay, asset)
            if offer is None:
                raise _Fail("no replies received from DHCP server")
            res.dora["offer"] = 1
            res.ok, res.ip = True, offer.yiaddr
            res.message = f"OFFER {offer.yiaddr} from {offer.server_id or self.server}"
        return self._run(asset, "discover", body)

    def request(self, asset: Asset) -> DHCPResult:
        def body(sock, relay, res):
            res.dora = {"discover": 1}
            offer, _ = self._discover(sock, relay, asset)
            if offer is None:
                raise _Fail("no replies received from DHCP server")
            res.dora.update(offer=1, request=1)
            sid = offer.server_id or self.server
            xid = W.new_xid()
            pkt = W.build_packet(W.REQUEST, asset.mac or "", xid, giaddr=relay,
                                 hostname=self._hostname(asset), requested_ip=offer.yiaddr, server_id=sid)
            reply = self._exchange(sock, pkt, xid, asset.mac or "", {W.ACK, W.NAK})
            if reply is None:
                raise _Fail("server sent no ACK")
            res.dora["nak" if reply.msg_type == W.NAK else "ack"] = 1
            if reply.msg_type == W.NAK:
                raise _Fail(f"server sent NAK for {offer.yiaddr} (is the range exhausted, or the "
                            "address reserved for another client?)")
            res.ok, res.ip = True, reply.yiaddr
            res.message = f"ACK {reply.yiaddr} from {sid}" + (f", lease {reply.lease_time}s" if reply.lease_time else "")
            self._save(asset, {"ip": reply.yiaddr, "server_id": sid, "lease_time": reply.lease_time})
        return self._run(asset, "request", body)

    def renew(self, asset: Asset) -> DHCPResult:
        def body(sock, relay, res):
            known = self._known(asset)
            if not known:
                raise _Fail("no known lease: run 'dhcp request' first")
            xid = W.new_xid()
            pkt = W.build_packet(W.REQUEST, asset.mac or "", xid, giaddr=relay, ciaddr=known["ip"],
                                 hostname=self._hostname(asset))
            reply = self._exchange(sock, pkt, xid, asset.mac or "", {W.ACK, W.NAK})
            if reply is None:
                raise _Fail("no replies received from DHCP server")
            if reply.msg_type == W.NAK:
                raise _Fail(f"server sent NAK: {known['ip']} is no longer this client's lease")
            res.ok, res.ip = True, reply.yiaddr or known["ip"]
            res.message = f"ACK (renewed) {res.ip}" + (f", lease {reply.lease_time}s" if reply.lease_time else "")
            self._save(asset, {"ip": res.ip, "server_id": known.get("server_id") or self.server,
                               "lease_time": reply.lease_time})
        return self._run(asset, "renew", body)

    def release(self, asset: Asset) -> DHCPResult:
        def body(sock, relay, res):
            known = self._known(asset)
            if not known:
                raise _Fail("no known lease to release")
            pkt = W.build_packet(W.RELEASE, asset.mac or "", W.new_xid(), giaddr=relay, ciaddr=known["ip"],
                                 server_id=known.get("server_id") or self.server)
            sock.sendto(pkt, (self.server, self.port))  # RELEASE has no reply
            res.ok, res.ip = True, known["ip"]
            res.message = f"RELEASE sent for {known['ip']} (the protocol gives no reply)"
            self._save(asset, None)
        return self._run(asset, "release", body)


class _Fail(Exception):
    """Internal: carries a user-facing failure message out of a DHCP operation."""


# --------------------------------------------------------------------------- factory / runner
def build_dhcp_provider(cfg: Config, dry_run: bool = False) -> DHCPProvider:
    choice = cfg.dhcp.provider
    if choice == "auto":
        if cfg.infrastructure.type == "mock":
            choice = "mock"
        else:  # prefer the real tool when installed, otherwise the built-in client
            choice = "dra" if shutil.which(cfg.dhcp.dra.binary) else "native"
    if choice == "mock":
        return MockDHCPProvider(state_path=Path(cfg.dhcp.dra.lease_dir) / "mock-leases.json")
    if not cfg.dhcp.server:
        raise ConfigError("dhcp.server is required for a real DHCP provider")
    if choice == "native":
        return NativeDHCPProvider(cfg.dhcp.server, cfg.dhcp.dra, cfg.dhcp.native, cfg.dhcp.port, dry_run=dry_run)
    provider = DRADHCPProvider(cfg.dhcp.server, cfg.dhcp.dra, cfg.dhcp.port, dry_run=dry_run)
    if not dry_run:
        problems = provider.check_binaries()
        if problems:
            raise ProviderError("DRA DHCP provider unavailable:\n  - " + "\n  - ".join(problems)
                                + "\nUse dhcp.provider: native (built in), --dry-run, or dhcp.provider: mock.")
    return provider


def run_dhcp_operation(provider: DHCPProvider, operation: str, assets: list[Asset],
                       delay: float = 0.0, sleep: Callable[[float], None] = time.sleep
                       ) -> list[DHCPResult]:
    """Run one operation per asset sequentially (DHCP load is deliberately gentle)."""
    results = []
    for i, asset in enumerate(assets):
        if i and delay > 0:
            sleep(delay)
        results.append(provider.perform(operation, asset))
    return results


# --------------------------------------------------------------------------- synthetic clients
def default_mac_prefix() -> str:
    """This runtime's synthetic MAC prefix: the one the Workspace Manager assigned (INFOBLOX_DEMO_DHCP_MAC_PREFIX), else a
    locally administered prefix derived from the runtime ID. The GUI shows the same value."""
    import hashlib
    import os
    env = os.environ.get("INFOBLOX_DEMO_DHCP_MAC_PREFIX")
    if env:
        return env
    try:
        import demo_allocator
        alloc = demo_allocator.get()
        if alloc:                                    # unique on this controller
            return alloc.mac_prefix(os.environ.get("INFOBLOX_DEMO_RUNTIME_ID", "default"))
    except Exception:
        pass
    d = hashlib.sha256(os.environ.get("INFOBLOX_DEMO_RUNTIME_ID", "default").encode()).digest()[:2]
    return "02:" + ":".join(f"{b:02x}" for b in d)


def synthetic_mac(prefix: str, index: int) -> str:
    parts = prefix.replace("-", ":").split(":")
    if len(parts) != 3 or any(len(x) != 2 for x in parts):
        raise ConfigError("--mac-prefix must contain exactly 3 octets, e.g. 02:dd:10")
    try:
        head = [int(x, 16) for x in parts]
    except ValueError:
        raise ConfigError("--mac-prefix must be hexadecimal, e.g. 02:dd:10") from None
    if head[0] & 1:
        raise ConfigError("--mac-prefix must be unicast (first octet must not have multicast bit set)")
    if not 1 <= index <= 0xFFFFFF:
        raise ConfigError("synthetic client index exceeds 24-bit MAC suffix")
    tail = [(index >> 16) & 0xff, (index >> 8) & 0xff, index & 0xff]
    return ":".join(f"{x:02x}" for x in head + tail)


RANGE_INDEX_STEP = 1000   # clients for the k-th extra range use MAC/host numbers k*1000+1, k*1000+2, ...


def synthetic_clients(count: int, start: int = 1, hostname_prefix: str = "demo-dhcp", mac_prefix: str | None = None,
                      ranges: list[tuple[str, str]] | None = None) -> list[Asset]:
    """Generated DHCP client identities, independent of Asset Insights (same rule for the CLI and the full demo).

    With more than one range in the scope, clients are spread over them round-robin so every range gets leases:
    the n-th client of range k asks for that range's n-th address (DHCP option 50 in DISCOVER, RFC 2131 4.3.1; the
    server offers it if free, otherwise another one, and the address actually granted is recorded). Clients of the
    first range keep numbers start, start+1, ... (their existing leases stay theirs); clients of the k-th extra range
    use start+k*1000+n, so they are new clients without a lease elsewhere that the server would hand back instead."""
    prefix = mac_prefix or default_mac_prefix()

    def client(i: int, want: str | None = None) -> Asset:
        return Asset(asset_id=f"{hostname_prefix}-{i:04d}", hostname=f"{hostname_prefix}-{i:04d}", mac=synthetic_mac(prefix, i),
                     macs=[synthetic_mac(prefix, i)], device_type="synthetic-dhcp-client", source="synthetic",
                     tags=["demo-synthetic"], ip=want, ipv4=want, ips=[want] if want else [])

    usable = []
    for lo, hi in ranges or []:
        try:
            a, b = ipaddress.IPv4Address(lo), ipaddress.IPv4Address(hi)
        except ValueError:
            continue
        if a <= b:
            usable.append((a, b))
    if len(usable) < 2:
        return [client(i) for i in range(start, start + count)]
    out = []
    for j in range(count):
        k, n = j % len(usable), j // len(usable)
        lo, hi = usable[k]
        want = lo + n
        out.append(client(start + k * RANGE_INDEX_STEP + n, str(want) if want <= hi else None))
    return out


def scope_ranges(cfg: Config) -> list[tuple[str, str]]:
    """(start, end) of every range of the demo DHCP scope, in config order (default range first)."""
    out = []
    for sn in getattr(cfg.ipam, "subnets", None) or []:
        for r in (sn.get("ranges") if isinstance(sn, dict) else None) or []:
            if isinstance(r, dict) and r.get("start") and r.get("end"):
                out.append((str(r["start"]), str(r["end"])))
    return out


def preferred_address(asset: Asset) -> str | None:
    """The address a synthetic client asks for (option 50 in DISCOVER), or None."""
    return asset.ipv4 if asset.source == "synthetic" and asset.ipv4 else None


# --------------------------------------------------------------------------- checks before sending
def _udp_port_in_use(port: int, proc_file: str = "/proc/net/udp") -> bool | None:
    """True when something on this host already holds UDP ``port`` (IPv4), None when it cannot be read."""
    try:
        lines = Path(proc_file).read_text().splitlines()[1:]
    except OSError:
        return None
    want = f"{port:04X}"
    return any(len(f := ln.split()) > 1 and f[1].rsplit(":", 1)[-1].upper() == want for ln in lines)


def _has_file_caps(path: str) -> bool | None:
    """True when the binary carries file capabilities (security.capability), None when it cannot be read."""
    import os
    try:
        return bool(os.getxattr(path, "security.capability"))
    except OSError as exc:
        return False if exc.errno in (errno.ENODATA, getattr(errno, "ENOATTR", errno.ENODATA)) else None
    except AttributeError:            # not Linux
        return None


def send_problems(cfg: Config, provider: DHCPProvider, proc_udp: str = "/proc/net/udp") -> list[str]:
    """Why DHCP would fail before a packet is sent: missing dras or its capabilities, UDP port already in
    use, or a relay address this host does not own. Empty list = go ahead. Mock providers are not checked."""
    import os
    if isinstance(provider, MockDHCPProvider):
        return []
    problems: list[str] = []
    if isinstance(provider, DRADHCPProvider):
        problems += provider.check_binaries()
        path = shutil.which(cfg.dhcp.dra.binary)
        if path and not provider.cfg.use_sudo and (hasattr(os, "geteuid") and os.geteuid() != 0):
            caps = _has_file_caps(path)
            if caps is False:
                problems.append(f"{path} has no file capabilities, so it cannot bind UDP {provider.port} as a normal "
                                "user. The image sets them with: setcap cap_net_bind_service,cap_net_raw+ep "
                                f"{path} (rebuild the image if this is missing).")
        listen = provider.port
    else:
        listen = getattr(getattr(provider, "native", None), "listen_port", 67)
    if _udp_port_in_use(listen, proc_udp):
        problems.append(f"UDP port {listen} is already in use on this host (another DHCP server, relay or client). "
                        f"Check: ss -ulpn | grep ':{listen} '")
    relays = {cfg.dhcp.dra.relay_agent_ip} | {e.get("relay") for e in cfg.dhcp.dra.relay_map}
    for relay in sorted(r for r in relays if r):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((relay, 0))         # an ephemeral port needs no privilege; only ownership of the address
        except OSError as exc:
            if exc.errno == errno.EADDRNOTAVAIL:
                problems.append(f"relay address (giaddr) {relay} is not an address of this host, so the server's "
                                "reply could not be received. Use this host's own address (ip -4 addr).")
        finally:
            s.close()
    return problems


# --------------------------------------------------------------------------- totals and lease check
def dora_totals(results: list[DHCPResult]) -> dict[str, int]:
    """Counts across the request results of one run (the numbers the CLI and GUI report)."""
    req = [r for r in results if r.operation == "request"]
    t = {"clients": len(req), "discover": 0, "offer": 0, "request": 0, "ack": 0, "nak": 0}
    for r in req:
        for k in ("discover", "offer", "request", "ack", "nak"):
            t[k] += int(r.dora.get(k, 0) or 0)
    t["leases"] = sum(1 for r in req if r.ok and r.ip and not r.dry_run)
    t["failed"] = sum(1 for r in req if not r.ok and not r.dry_run)
    for state in ("confirmed", "pending", "unavailable"):
        t[state] = sum(1 for r in req if r.lease_check == state)
    return t


def format_totals(t: dict[str, int]) -> str:
    line = (f"clients {t['clients']}: DISCOVER {t['discover']}, OFFER {t['offer']}, REQUEST {t['request']}, "
            f"ACK {t['ack']}, NAK {t['nak']}; leases {t['leases']}, failed {t['failed']}")
    if t["confirmed"] or t["pending"] or t["unavailable"]:
        line += (f"; in portal: confirmed {t['confirmed']}, not visible yet {t['pending']}, "
                 f"check unavailable {t['unavailable']}")
    return line


def _mentions_mac(record: Any, mac: str | None) -> bool:
    """The lease record names this client's MAC. The lease field names are not documented, so the whole
    record is searched, in the usual separators (aa:bb:.., aa-bb-.., aabb..)."""
    if not mac:
        return True
    text = json.dumps(record).lower()
    m = mac.lower()
    return any(form in text for form in (m, m.replace(":", "-"), m.replace(":", "")))


def verify_leases(results: list[DHCPResult], lookup: Callable[[str], Any], wait_seconds: float,
                  interval: float = 20.0, sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic,
                  progress: Callable[[str], None] | None = None) -> None:
    """Look each leased address up in the portal (``lookup(ip)`` returns a record or None) until all are
    found or ``wait_seconds`` passes. Sets ``lease_check``: confirmed, pending (not visible yet: leases have
    taken minutes to appear) or unavailable (the lookup itself failed). Leases are never released here."""
    todo = [r for r in results if r.operation == "request" and r.ok and r.ip and not r.dry_run]
    if not todo:
        return
    deadline = clock() + max(0.0, wait_seconds)
    while True:
        for r in todo:
            if r.lease_check == "confirmed":
                continue
            try:
                rec = lookup(r.ip)
            except Exception as exc:          # API errors must not turn a granted lease into a failure
                r.lease_check = "unavailable"
                log.info("lease lookup for %s failed: %s", r.ip, str(exc).splitlines()[0])
                continue
            r.lease_check = "confirmed" if rec and _mentions_mac(rec, r.mac) else "pending"
        left = [r for r in todo if r.lease_check == "pending"]
        if not left or clock() + interval > deadline:
            return
        if progress:
            progress(f"{len(todo) - len(left)}/{len(todo)} lease(s) visible in the portal; checking again in "
                     f"{interval:.0f}s")
        sleep(interval)
