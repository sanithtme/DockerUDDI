"""Readiness check for the capability-scoped traffic helpers baked into the demo image.

The runtime is a non-root process with no effective capabilities. Raw-socket and UDP 67 traffic goes
through two binaries with file capabilities, which only work if the container's bounding set allows them
(--cap-add NET_RAW --cap-add NET_BIND_SERVICE):

* ``dras``            DHCP relay simulator, needs cap_net_bind_service (binds UDP 67)
* ``ibdemo-dnssend``  spoof-mode DNS sender, needs cap_net_raw (drops it after opening its socket)

Nothing here sends a packet: dras is checked through its file-capability attribute, and the DNS helper is
started (it opens its socket and prints READY) and then closed.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess

CAP_NET_BIND_SERVICE = 10
CAP_NET_RAW = 13
NAMES = {CAP_NET_BIND_SERVICE: "cap_net_bind_service", CAP_NET_RAW: "cap_net_raw"}


def file_caps(path: str) -> tuple[set[int], bool] | None:
    """(permitted capabilities, effective flag) from security.capability, or None if absent/unreadable."""
    try:
        raw = os.getxattr(path, "security.capability")
    except (OSError, AttributeError):
        return None
    if len(raw) < 12:
        return None
    magic, p0 = struct.unpack_from("<II", raw, 0)
    p1 = struct.unpack_from("<I", raw, 12)[0] if len(raw) >= 16 else 0
    bits = p0 | (p1 << 32)
    return {c for c in range(64) if bits >> c & 1}, bool(magic & 1)


def bounding_set(status_path: str = "/proc/self/status") -> set[int] | None:
    try:
        for line in open(status_path, encoding="ascii"):
            if line.startswith("CapBnd:"):
                bits = int(line.split()[1], 16)
                return {c for c in range(64) if bits >> c & 1}
    except OSError:
        pass
    return None


def _check_file_caps(path: str | None, name: str, need: int, bnd: set[int] | None) -> tuple[bool, str]:
    if not path:
        return False, f"{name} not installed"
    caps = file_caps(path)
    if not caps or need not in caps[0] or not caps[1]:
        return False, f"{name} lacks file capability {NAMES[need]}+ep"
    if bnd is not None and need not in bnd:
        return False, f"container does not allow {NAMES[need]} (add --cap-add {NAMES[need][4:].upper()})"
    return True, f"{name} ok"


def check(dnssend: str | None = None, dras: str | None = None, run=subprocess.run) -> tuple[bool, str]:
    """(ok, detail) for both helpers. ``dnssend``/``dras`` override the PATH lookup (tests)."""
    bnd = bounding_set()
    dnssend = dnssend or shutil.which(os.environ.get("INFOBLOX_DEMO_DNSSEND") or "ibdemo-dnssend")
    dras = dras or shutil.which("dras")
    ok_dhcp, d_dhcp = _check_file_caps(dras, "dras (DHCP)", CAP_NET_BIND_SERVICE, bnd)
    ok_dns, d_dns = _check_file_caps(dnssend, "ibdemo-dnssend (DNS spoof)", CAP_NET_RAW, bnd)
    if ok_dns:
        try:   # opens its raw socket, drops capabilities, prints READY; EOF on stdin makes it exit
            p = run([dnssend, "--server", "10.255.255.254"], input="", capture_output=True, text=True, timeout=5)
            first = (p.stdout or "").splitlines()[:1]
            if first != ["READY"]:
                ok_dns, d_dns = False, f"ibdemo-dnssend: {(first[0] if first else 'no output').removeprefix('ERR ')}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            ok_dns, d_dns = False, f"ibdemo-dnssend could not start: {exc}"
    return ok_dhcp and ok_dns, f"{d_dhcp}; {d_dns}"
