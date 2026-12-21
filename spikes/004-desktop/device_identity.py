"""Local P-256 proof-of-possession prototype. Approval is a trusted local operation."""
from hashlib import sha256
from secrets import token_bytes
from threading import Lock
from time import monotonic
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

_DOMAIN = b'remote-control/device-proof/v1\x00'
_SCOPES = {'view': b'\x01', 'control': b'\x02'}
_TICKET_SIZE = len(_DOMAIN) + 16 + 32 + 1 + 16 + 32


def challenge_matches(ticket, host_id, public_der, scope):
    if scope not in _SCOPES or len(ticket) != _TICKET_SIZE:
        return False
    return ticket.startswith(_DOMAIN + host_id.bytes + sha256(public_der).digest() + _SCOPES[scope])


class DeviceIdentity:
    def __init__(self, grants, host_id, *, clock=monotonic):
        if not isinstance(host_id, UUID):
            raise TypeError('host_id must be a UUID')
        self._grants, self._host_id, self._clock = grants, host_id, clock
        self._pending = {}
        self._lock = Lock()

    @staticmethod
    def _parse(public_der):
        if not isinstance(public_der, bytes) or not 1 <= len(public_der) <= 128:
            raise ValueError('invalid public key encoding')
        key = serialization.load_der_public_key(public_der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('expected a P-256 public key')
        canonical = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if public_der != canonical:
            raise ValueError('public key must use canonical SubjectPublicKeyInfo DER')
        digest = sha256(canonical).digest()
        return key, digest, UUID(bytes=digest[:16])

    def approve(self, public_der, *, control):
        _, _, peer = self._parse(public_der)
        self._grants.grant(peer, control=control)
        return peer

    def issue(self, public_der, scope):
        if scope not in _SCOPES:
            raise ValueError('unknown scope')
        key, digest, peer = self._parse(public_der)
        lease = self._grants.open(peer, scope)
        if lease is None:
            return None
        with self._lock:
            now = self._clock()
            for ticket, (_, _, expiry) in list(self._pending.items()):
                if expiry <= now:
                    del self._pending[ticket]
            if len(self._pending) >= 128:
                return None
            ticket = (_DOMAIN + self._host_id.bytes + digest + _SCOPES[scope]
                      + bytes.fromhex(lease.generation) + token_bytes(32))
            self._pending[ticket] = (key, lease, now + 30)
        return ticket

    def verify(self, ticket, signature):
        if not isinstance(ticket, bytes) or len(ticket) != _TICKET_SIZE:
            return None
        with self._lock:
            entry = self._pending.pop(ticket, None)
        if entry is None:
            return None
        key, lease, expiry = entry
        if self._clock() >= expiry or not isinstance(signature, bytes) or not 1 <= len(signature) <= 72:
            return None
        try:
            key.verify(signature, ticket, ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError):
            return None
        if self._clock() >= expiry or not self._grants.current(lease):
            return None
        return lease
