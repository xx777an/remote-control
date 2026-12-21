import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from device_grants import DeviceGrants
from device_identity import DeviceIdentity


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def sign(key, ticket):
    return key.sign(ticket, ec.ECDSA(hashes.SHA256()))


class IdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.grants = DeviceGrants(Path(tmp.name) / 'test.sqlite')
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.pub = public(self.key)
        self.now = 0
        self.auth = DeviceIdentity(self.grants, uuid4(), clock=lambda: self.now)

    def test_approval_scope_and_one_time_proof(self):
        self.assertIsNone(self.auth.issue(self.pub, 'view'))
        peer = self.auth.approve(self.pub, control=False)
        self.assertIsNone(self.auth.issue(self.pub, 'control'))
        ticket = self.auth.issue(self.pub, 'view')
        proof = sign(self.key, ticket)
        lease = self.auth.verify(ticket, proof)
        self.assertEqual((lease.peer, lease.scope), (peer, 'view'))
        self.assertIsNone(self.auth.verify(ticket, proof))

    def test_wrong_key_expiry_and_regrant_invalidate_pending_proof(self):
        peer = self.auth.approve(self.pub, control=True)
        ticket = self.auth.issue(self.pub, 'control')
        self.assertIsNone(self.auth.verify(ticket, sign(ec.generate_private_key(ec.SECP256R1()), ticket)))
        self.assertIsNone(self.auth.verify(ticket, sign(self.key, ticket)))
        ticket = self.auth.issue(self.pub, 'control')
        self.now += 30
        self.assertIsNone(self.auth.verify(ticket, sign(self.key, ticket)))
        ticket = self.auth.issue(self.pub, 'control')
        self.grants.revoke(peer)
        self.auth.approve(self.pub, control=True)
        self.assertIsNone(self.auth.verify(ticket, sign(self.key, ticket)))
        fresh = self.auth.issue(self.pub, 'control')
        self.assertTrue(self.grants.current(self.auth.verify(fresh, sign(self.key, fresh))))

    def test_foreign_host_and_malformed_keys(self):
        self.auth.approve(self.pub, control=False)
        other = DeviceIdentity(self.grants, uuid4())
        ours = self.auth.issue(self.pub, 'view')
        theirs = other.issue(self.pub, 'view')
        self.assertIsNone(other.verify(theirs, sign(self.key, ours)))
        with self.assertRaises(ValueError):
            self.auth.issue(b'invalid', 'view')
        with self.assertRaises(ValueError):
            self.auth.approve(public(ec.generate_private_key(ec.SECP384R1())), control=True)

    def test_pending_proofs_are_bounded_and_expire(self):
        self.auth.approve(self.pub, control=False)
        tickets = {self.auth.issue(self.pub, 'view') for _ in range(128)}
        self.assertEqual(len(tickets), 128)
        self.assertNotIn(None, tickets)
        self.assertIsNone(self.auth.issue(self.pub, 'view'))
        self.now += 30
        self.assertIsNotNone(self.auth.issue(self.pub, 'view'))
