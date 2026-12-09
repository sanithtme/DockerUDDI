"""Host-wide reservation registry shared by every runtime on this controller (all realms).

All Infoblox realms share one AWS account, VPC, route table and VGW, so a service network or tunnel CIDR chosen by two
deployments would put overlapping BGP routes on the shared route table. AWS tags only show a deployment's networks
once its customer gateways exist (up to ~15 minutes after it starts), and a dry-run plan never shows in AWS at all. This
registry closes that window: every runtime container mounts the same directory at ``/registry`` and reserves its
networks inside one SQLite transaction (``BEGIN IMMEDIATE`` takes the database write lock, which works across
containers because they share the host kernel and run as the same UID).

Reservations:
- ``service`` (one /24 per deployment) and ``tunnel`` (two /30 per deployment), also checked against what AWS already
  shows, so deployments made before the registry existed are respected;
- ``mac_prefix`` (one per runtime) for synthetic DHCP clients.

A dry-run plan's reservation is a lease (``PLAN_LEASE_HOURS``); a real deployment's reservation does not expire and is
released only after cleanup has verified that its resources are gone. The DHCP lock serialises synthetic DHCP across
runtimes, because every runtime shares the host network and UDP 67.

Path: ``INFOBLOX_DEMO_REGISTRY_DB`` (the installer and Workspace Manager set ``/registry/allocations.db``). When it is not
set, :func:`get` returns None and callers keep the previous per-runtime behaviour.
"""
from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import os
import sqlite3
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - runtimes are Linux
    fcntl = None

PLAN_LEASE_HOURS = 24
ENV = 'INFOBLOX_DEMO_REGISTRY_DB'


def _now():
    return time.time()


def _iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t)) if t else None


class AllocationError(RuntimeError):
    pass


class Allocator:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS reservations(
                kind TEXT NOT NULL, value TEXT NOT NULL, owner TEXT NOT NULL, runtime_id TEXT, realm TEXT,
                state TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL,
                PRIMARY KEY(kind, value))''')
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=60, isolation_level=None)
        try:
            db.execute('PRAGMA busy_timeout=60000')
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def _txn(self):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')           # one writer at a time across every runtime on the host
            try:
                yield db
                db.execute('COMMIT')
            except BaseException:
                db.execute('ROLLBACK')
                raise

    @staticmethod
    def _held(db, kind, now):
        """{value: owner} of live reservations (released and expired leases are free)."""
        rows = db.execute("SELECT value, owner FROM reservations WHERE kind=? AND state!='released' "
                          "AND (expires_at IS NULL OR expires_at>?)", (kind, now)).fetchall()
        return dict(rows)

    def _put(self, db, kind, value, owner, runtime_id, realm, state, expires, now):
        db.execute('''INSERT INTO reservations(kind,value,owner,runtime_id,realm,state,created_at,updated_at,expires_at)
                      VALUES(?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(kind,value) DO UPDATE SET owner=excluded.owner, runtime_id=excluded.runtime_id,
                      realm=excluded.realm, state=excluded.state, updated_at=excluded.updated_at, expires_at=excluded.expires_at''',
                   (kind, value, owner, runtime_id, realm, state, now, now, expires))

    def reserve_networks(self, deployment_id, *, pool, prefix, tunnel_candidates, aws_service, aws_tunnels,
                         planned_service=None, planned_tunnels=None, runtime_id=None, realm=None, lease=False):
        """Reserve one service network and two tunnel CIDRs for ``deployment_id`` atomically.

        Planned values (from a saved plan or checkpoint) are reserved exactly, or refused if another deployment holds
        them. Otherwise the first free values are chosen, skipping live reservations and what AWS already uses. Calling
        again for the same deployment returns its reservation (and turns a lease into a permanent one when lease=False).
        Returns (service_cidr, [tunnel_cidr, tunnel_cidr])."""
        now = _now(); expires = now + PLAN_LEASE_HOURS * 3600 if lease else None
        state = 'leased' if lease else 'reserved'
        with self._txn() as db:
            held_s, held_t = self._held(db, 'service', now), self._held(db, 'tunnel', now)
            mine_s = [v for v, o in held_s.items() if o == deployment_id]
            mine_t = sorted(v for v, o in held_t.items() if o == deployment_id)

            def check(kind, held, value):
                owner = held.get(value)
                if owner and owner != deployment_id:
                    raise AllocationError(f'{kind} {value} is reserved by deployment {owner} on this controller (another runtime or realm). '
                                          'Plan again to get a free one; no changes were made.')

            if planned_service:
                check('Service network', held_s, planned_service); svc = planned_service
            elif mine_s:
                svc = mine_s[0]
            else:
                svc = next((str(n) for n in ipaddress.ip_network(pool).subnets(new_prefix=prefix)
                            if str(n) not in held_s and str(n) not in aws_service), None)
                if not svc:
                    raise AllocationError(f'No free service network left in {pool} (shared by every realm on this controller)')
            if planned_tunnels:
                for t in planned_tunnels: check('Tunnel CIDR', held_t, t)
                tun = list(planned_tunnels)
            elif len(mine_t) >= 2:
                tun = mine_t[:2]
            else:
                tun = [c for c in tunnel_candidates if c not in held_t and c not in aws_tunnels][:2]
                if len(tun) < 2:
                    raise AllocationError('No free pair of tunnel inside CIDRs left (shared by every realm on this controller)')
            self._put(db, 'service', svc, deployment_id, runtime_id, realm, state, expires, now)
            for t in tun:
                self._put(db, 'tunnel', t, deployment_id, runtime_id, realm, state, expires, now)
            # A deployment holds exactly what it was given: drop any older picks of its own.
            db.execute("UPDATE reservations SET state='released', updated_at=? WHERE owner=? AND kind IN ('service','tunnel') "
                       "AND value NOT IN (?,?,?)", (now, deployment_id, svc, *tun))
        return svc, tun

    def release(self, deployment_id):
        """Free a deployment's networks. Call only after cleanup has verified its resources are gone."""
        now = _now()
        with self._txn() as db:
            n = db.execute("UPDATE reservations SET state='released', updated_at=? WHERE owner=? AND state!='released'",
                           (now, deployment_id)).rowcount
        return n

    def mac_prefix(self, runtime_id):
        """A locally administered 3-octet MAC prefix unique to this runtime on the host (stable across calls)."""
        now = _now()
        with self._txn() as db:
            row = db.execute("SELECT value FROM reservations WHERE kind='mac_prefix' AND owner=? AND state!='released'", (runtime_id,)).fetchone()
            if row:
                return row[0]
            held = self._held(db, 'mac_prefix', now)
            seed = int.from_bytes(hashlib.sha256(runtime_id.encode()).digest()[:2], 'big')
            for i in range(65536):
                n = (seed + i) % 65536
                value = f'02:{n >> 8:02x}:{n & 0xff:02x}'
                if value not in held:
                    self._put(db, 'mac_prefix', value, runtime_id, runtime_id, None, 'reserved', None, now)
                    return value
        raise AllocationError('No free synthetic MAC prefix left on this controller')

    def rows(self, kind=None):
        with self._db() as db:
            q = 'SELECT kind,value,owner,runtime_id,realm,state,created_at,updated_at,expires_at FROM reservations'
            rs = db.execute(q + (' WHERE kind=?' if kind else '') + ' ORDER BY kind,value', ((kind,) if kind else ())).fetchall()
        keys = ('kind', 'value', 'owner', 'runtime_id', 'realm', 'state', 'created_at', 'updated_at', 'expires_at')
        return [{**dict(zip(keys, r)), 'created_at': _iso(r[6]), 'updated_at': _iso(r[7]), 'expires_at': _iso(r[8])} for r in rs]

    @contextlib.contextmanager
    def dhcp_lock(self, timeout=120.0):
        """Host-wide lock for sending synthetic DHCP: every runtime shares the host network and UDP 67."""
        with open(self.path.parent / 'dhcp.lock', 'a+') as fp:
            if fcntl:
                end = _now() + timeout
                while True:
                    try:
                        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); break
                    except BlockingIOError:
                        if _now() >= end:
                            raise AllocationError('Another runtime on this controller is sending DHCP traffic; try again in a minute.')
                        time.sleep(0.5)
            try:
                yield
            finally:
                if fcntl:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def get():
    """The shared allocator, or None when this runtime has no registry mount (previous behaviour)."""
    path = os.environ.get(ENV)
    return Allocator(path) if path else None


@contextlib.contextmanager
def dhcp_lock(timeout=120.0):
    a = get()
    if a is None:
        yield
        return
    with a.dhcp_lock(timeout):
        yield
