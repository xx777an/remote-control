import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import serialization

from device_grants import DeviceGrants
from device_identity import DeviceIdentity
from windows_identity import WindowsIdentity


class WindowsIdentityTests(unittest.TestCase):
    def test_reopens_same_device_and_signs_in_separate_process(self):
        with tempfile.TemporaryDirectory() as workspace:
            root = Path(workspace)
            path = root / 'client.sqlite'
            client = WindowsIdentity(path)
            grants_path = root / 'host.sqlite'
            host_id = uuid4()
            host = DeviceIdentity(DeviceGrants(grants_path), host_id)
            peer = host.approve(client.public(), control=False)
            host = DeviceIdentity(DeviceGrants(grants_path), host_id)
            self.assertIsNone(host.issue(client.public(), 'control'))
            ticket = host.issue(client.public(), 'view')
            code = "import sys; from windows_identity import WindowsIdentity; k=WindowsIdentity(sys.argv[1]); print(k.public().hex()); print(k.sign(bytes.fromhex(sys.stdin.read())).hex())"
            run = subprocess.run([sys.executable, '-c', code, str(path)], input=ticket.hex(),
                                 capture_output=True, text=True, check=True, timeout=10)
            public, signature = map(bytes.fromhex, run.stdout.splitlines())
            self.assertEqual(public, client.public())
            lease = host.verify(ticket, signature)
            self.assertEqual(lease.peer, peer)
            DeviceGrants(grants_path).revoke(peer)
            reopened = DeviceGrants(grants_path)
            self.assertFalse(reopened.current(lease))
            self.assertIsNone(DeviceIdentity(reopened, host_id).issue(public, 'view'))
            with closing(sqlite3.connect(path)) as db:
                encrypted = db.execute('SELECT protected FROM identity').fetchone()[0]
                with self.assertRaises(ValueError):
                    serialization.load_der_private_key(encrypted, password=None)

    def test_corrupt_protected_record_fails_closed(self):
        with tempfile.TemporaryDirectory() as workspace:
            path = Path(workspace) / 'client.sqlite'
            WindowsIdentity(path)
            damaged = os.urandom(64)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('UPDATE identity SET protected=?', (damaged,))
            with self.assertRaises(OSError):
                WindowsIdentity(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT protected FROM identity').fetchone()[0], damaged)
