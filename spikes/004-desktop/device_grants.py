"""Local authorization for already verified device identities; not a pairing protocol."""
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from uuid import UUID, uuid4


@dataclass(frozen=True)
class Lease:
    peer: UUID
    scope: str
    generation: str


class DeviceGrants:
    def __init__(self, path):
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS grants (peer TEXT PRIMARY KEY, '
                       'generation TEXT NOT NULL, control INTEGER NOT NULL CHECK (control IN (0,1)))')

    def _connect(self):
        return sqlite3.connect(self._path, timeout=1)

    @staticmethod
    def _id(peer):
        if not isinstance(peer, UUID):
            raise TypeError('expected a verified UUID')
        return peer.hex

    def grant(self, peer, *, control):
        if type(control) is not bool:
            raise TypeError('control must be explicitly true or false')
        with closing(self._connect()) as db, db:
            db.execute('INSERT INTO grants VALUES (?, ?, ?) ON CONFLICT(peer) DO UPDATE '
                       'SET generation=excluded.generation, control=excluded.control',
                       (self._id(peer), uuid4().hex, control))

    def revoke(self, peer):
        with closing(self._connect()) as db, db:
            db.execute('DELETE FROM grants WHERE peer=?', (self._id(peer),))

    @staticmethod
    def _row(db, peer, scope):
        if scope not in ('view', 'control'):
            raise ValueError('unknown authorization scope')
        row = db.execute('SELECT generation, control FROM grants WHERE peer=?', (peer,)).fetchone()
        return row[0] if row and (scope == 'view' or row[1]) else None

    def open(self, peer, scope):
        with closing(self._connect()) as db:
            generation = self._row(db, self._id(peer), scope)
            return Lease(peer, scope, generation) if generation else None

    def current(self, lease):
        return isinstance(lease, Lease) and self.open(lease.peer, lease.scope) == lease

    def run(self, lease, operation):
        if not isinstance(lease, Lease):
            raise PermissionError('missing authorization')
        # Serialize a bounded local operation with grant changes. Never do I/O in operation.
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            generation = self._row(db, self._id(lease.peer), lease.scope)
            if generation is None or generation != lease.generation:
                raise PermissionError('stale authorization')
            return operation()
