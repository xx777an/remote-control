import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from uuid import UUID, uuid4

from device_grants import DeviceGrants


@dataclass(frozen=True)
class Device:
    id: UUID
    name: str
    public_der: bytes
    scope: str
    last_seen: float
    revoked: bool


ONLINE_SECONDS = 120


class DeviceRegistry:
    """Named device list on top of the grant store: rename, online state, one-click reconnect."""

    def __init__(self, path, *, clock=time.time):
        self._path = path
        self._clock = clock
        self._grants = DeviceGrants(path)
        with closing(self._connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, '
                       'public_der BLOB NOT NULL, scope TEXT NOT NULL, last_seen REAL NOT NULL, '
                       'revoked INTEGER NOT NULL DEFAULT 0)')

    def _connect(self):
        return sqlite3.connect(self._path, timeout=1)

    @staticmethod
    def _name(name):
        text = str(name).strip()
        if not 1 <= len(text) <= 48 or any(ch in text for ch in '\x00\r\n'):
            raise ValueError('device name must be 1-48 printable characters')
        return text

    def add(self, name, public_der, *, control=False, seen=None):
        if not isinstance(public_der, (bytes, bytearray)) or not public_der:
            raise TypeError('public key material required')
        device_id = uuid4()
        self._grants.grant(device_id, control=control)
        with closing(self._connect()) as db, db:
            db.execute('INSERT INTO devices VALUES (?, ?, ?, ?, ?, 0)',
                       (device_id.hex, self._name(name), bytes(public_der),
                        'control' if control else 'view', self._clock() if seen is None else seen))
        return device_id

    def devices(self):
        with closing(self._connect()) as db:
            rows = db.execute('SELECT id, name, public_der, scope, last_seen, revoked FROM devices').fetchall()
        now = self._clock()
        items = [Device(UUID(row[0]), row[1], row[2], row[3], row[4], bool(row[5])) for row in rows]
        return sorted(items, key=lambda item: (not self.online(item, now), item.name.lower()))

    def online(self, device, now=None):
        now = self._clock() if now is None else now
        return not device.revoked and now - device.last_seen <= ONLINE_SECONDS

    def rename(self, device_id, name):
        with closing(self._connect()) as db, db:
            changed = db.execute('UPDATE devices SET name=? WHERE id=? AND revoked=0',
                                 (self._name(name), device_id.hex)).rowcount
        if changed != 1:
            raise LookupError('device not found or revoked')

    def touch(self, device_id):
        with closing(self._connect()) as db, db:
            db.execute('UPDATE devices SET last_seen=? WHERE id=? AND revoked=0',
                       (self._clock(), device_id.hex))

    def set_scope(self, device_id, control):
        with closing(self._connect()) as db, db:
            row = db.execute('SELECT revoked FROM devices WHERE id=?', (device_id.hex,)).fetchone()
            if row is None or row[0]:
                raise LookupError('device not found or revoked')
            db.execute('UPDATE devices SET scope=? WHERE id=?',
                       ('control' if control else 'view', device_id.hex))
        self._grants.grant(device_id, control=control)

    def connect(self, device_id, *, scope='view'):
        """One-click reconnect: returns a fresh lease or None when revoked/unknown/under-scoped."""
        with closing(self._connect()) as db:
            row = db.execute('SELECT scope, revoked FROM devices WHERE id=?', (device_id.hex,)).fetchone()
        if row is None or row[0] == 0:
            return None
        granted, revoked = row
        if revoked or (scope == 'control' and granted != 'control'):
            return None
        self.touch(device_id)
        return self._grants.open(device_id, scope)

    def revoke(self, device_id):
        with closing(self._connect()) as db, db:
            db.execute('UPDATE devices SET revoked=1 WHERE id=?', (device_id.hex,))
        self._grants.revoke(device_id)

    def alive(self, lease):
        return self._grants.current(lease)
