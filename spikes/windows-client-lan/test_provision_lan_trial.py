import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization
import win32security as ws

import provision_lan_trial as provision
import lan_backend

A, B, C = '310000001', '310000002', '310000003'
ENTRIES = (A, B, C)
ENTRY = Path(__file__).with_name('lan_backend.py')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Issuance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes' / 'cache' / 'scratch'
        scratch.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix='s91-identity-', dir=scratch)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ca = self.root / 'offline'
        self.passphrase = os.urandom(32).hex().encode('ascii')
        provision.create_ca(self.ca, self.passphrase)
        self.pending = {}
        self.roster = []
        self.csrs = self.root / 'public-requests'
        self.csrs.mkdir()
        self.hits = asyncio.Queue()
        ports = {}
        for name in lan_backend.CHANNELS:
            async def echo(reader, writer, name=name):
                self.hits.put_nowait(name)
                try:
                    writer.write(name.encode() + b':' + await reader.readexactly(4))
                    await writer.drain()
                finally:
                    writer.close()
                    await writer.wait_closed()
            server = await asyncio.start_server(echo, '127.0.0.1', 0)
            self.addAsyncCleanup(server.wait_closed)
            self.addCleanup(server.close)
            ports[name] = server.sockets[0].getsockname()[1]
        for index, code in enumerate(ENTRIES):
            self.pending[code] = self.root / ('pending-' + code)
            csr = provision.create_request(self.pending[code], code)
            (self.csrs / (code + '.csr')).write_bytes(csr)
            self.roster.append(dict(code=code, server_name=f'node-{index}.s91.invalid',
                                    listen=dict(address='127.0.0.1', port=0), channels=ports.copy(),
                                    csr_sha256=sha(csr)))
        # Reserve listener ports simultaneously to avoid duplicate allocations.
        with socket.socket() as a, socket.socket() as b, socket.socket() as c:
            for machine, sock in zip(self.roster, (a, b, c)):
                sock.bind(('127.0.0.1', 0))
                machine['listen']['port'] = sock.getsockname()[1]
        self.release, self.pin = self.issue()

    def issue(self):
        release = provision.issue(self.ca, self.passphrase, self.roster, self.csrs)
        return release, sha(release)

    def install(self, code, suffix='', *, pending=None, release=None, pin=None):
        root = self.root / (code + suffix)
        root.mkdir(exist_ok=True)
        provision.install(pending or self.pending[code], root, release or self.release, pin or self.pin)
        return root / 'device'

    def test_public_release_and_exact_device_layout(self):
        self.assertNotIn(b'PRIVATE KEY', self.release)
        with self.assertRaises((ValueError, TypeError)):
            serialization.load_pem_private_key((self.ca / 'ca.key').read_bytes(), None)
        keys, pins = set(), set()
        for code in ENTRIES:
            device = self.install(code)
            self.assertEqual({p.name for p in device.iterdir()}, {'code.txt', 'config.json', 'ca.pem', 'device.pem', 'device.key'})
            self.assertEqual((device / 'code.txt').read_text('ascii').strip(), code)
            cfg = lan_backend.load_config(device / 'config.json')
            self.assertEqual(set(cfg.peers), set(ENTRIES) - {code})
            cert = x509.load_pem_x509_certificate((device / 'device.pem').read_bytes())
            pins.add(sha(cert.public_bytes(serialization.Encoding.DER)))
            keys.add(cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
            for path in (self.pending[code], self.pending[code] / 'device.key', device, device / 'device.key', self.ca / 'ca.key'):
                sd = ws.GetNamedSecurityInfo(str(path), ws.SE_FILE_OBJECT, ws.DACL_SECURITY_INFORMATION | ws.OWNER_SECURITY_INFORMATION)
                acl = sd.GetSecurityDescriptorDacl()
                self.assertEqual(acl.GetAceCount(), 2)
                self.assertEqual({ws.ConvertSidToStringSid(acl.GetAce(i)[2]) for i in range(2)},
                                 {ws.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()), 'S-1-5-18'})
        self.assertEqual((len(keys), len(pins)), (3, 3))

    def test_enrollment_refuses_substituted_csr_and_duplicate_inventory(self):
        (self.csrs / (A + '.csr')).write_bytes((self.csrs / (B + '.csr')).read_bytes())
        with self.assertRaisesRegex(ValueError, 'CSR digest'):
            self.issue()
        self.roster[1]['server_name'] = self.roster[0]['server_name']
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.issue()

    def test_rejects_release_tamper_even_if_digest_is_updated(self):
        envelope = json.loads(self.release)
        payload = envelope['payload']
        payload['machines'][0]['listen']['port'] += 1
        changed = json.dumps(envelope).encode('ascii')
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.install(A, release=changed)
        with self.assertRaisesRegex(ValueError, 'signature'):
            self.install(A, release=changed, pin=sha(changed))
        self.assertFalse((self.root / A / 'device').exists())

    def test_valid_release_cannot_install_against_wrong_key_or_overwrite(self):
        replacement = self.root / 'replacement'
        provision.create_request(replacement, A)
        with self.assertRaisesRegex(ValueError, 'local key'):
            self.install(A, pending=replacement)
        self.assertFalse((self.root / A / 'device').exists())
        device = self.install(A)
        original = (device / 'config.json').read_bytes()
        with self.assertRaises(FileExistsError):
            self.install(A)
        self.assertEqual((device / 'config.json').read_bytes(), original)
        self.assertEqual(list(device.parent.iterdir()), [device])

    async def start(self, device):
        proc = await asyncio.create_subprocess_exec(sys.executable, '-B', str(ENTRY), str(device / 'config.json'),
                                                     stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.finish, proc)
        await self.expect(proc, 'READY')
        return proc

    async def finish(self, proc):
        if proc.returncode is None:
            try:
                await self.send(proc, 'QUIT')
                await asyncio.wait_for(proc.communicate(), 5)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.communicate()
        self.assertEqual(proc.returncode, 0)

    async def expect(self, proc, line):
        got = (await asyncio.wait_for(proc.stdout.readline(), 5)).decode('ascii').strip()
        self.assertTrue(got.startswith(line) if line.endswith(' ') else got == line, (line, got))
        return got.split()[1:]

    @staticmethod
    async def send(proc, line):
        proc.stdin.write((line + chr(10)).encode('ascii'))
        await proc.stdin.drain()

    async def test_sidecars_use_generated_identity_in_both_roles_after_rotation(self):
        old_a = self.install(A, '-old')
        old_pin = sha(ssl.PEM_cert_to_DER_cert((old_a / 'device.pem').read_text('ascii')))
        self.pending[A] = self.root / 'rotated-a'
        csr = provision.create_request(self.pending[A], A)
        (self.csrs / (A + '.csr')).write_bytes(csr)
        self.roster[0]['csr_sha256'] = sha(csr)
        self.release, self.pin = self.issue()
        current = {code: self.install(code) for code in ENTRIES}
        b_config = json.loads((current[B] / 'config.json').read_bytes())
        self.assertNotEqual(b_config['peers'][A]['pin'], old_pin)
        b = await self.start(current[B])
        await self.send(b, 'PASSWORD 012345')
        # Observe stale identity deny without sending an application credential.
        old_ctx = lan_backend.load_config(old_a / 'config.json').contexts[0]
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(
                *lan_backend.load_config(current[B] / 'config.json').listen,
                ssl=old_ctx, server_hostname=self.roster[1]['server_name']), 5)
        except (ConnectionError, ssl.SSLError):
            pass
        else:
            try:
                self.assertEqual(await asyncio.wait_for(reader.read(1), 5), b'')
            except (ConnectionError, ssl.SSLError):
                pass
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionError, ssl.SSLError):
                    pass
        self.assertTrue(self.hits.empty())
        a = await self.start(current[A])
        for controller, host, destination in ((a, b, B), (b, a, A)):
            await self.send(host, 'PASSWORD 012345')
            await self.send(host, 'ACCEPT')
            await self.expect(host, 'ERROR NO_REQUEST')
            await self.send(controller, f'CONNECT {destination} 012345')
            await self.expect(host, 'HOST')
            ports = await self.expect(controller, 'VIEW ')
            for channel, port in zip(lan_backend.CHANNELS, ports, strict=True):
                reader, writer = await asyncio.open_connection('127.0.0.1', int(port))
                try:
                    writer.write(b'test')
                    await writer.drain()
                    self.assertEqual(await asyncio.wait_for(reader.readexactly(len(channel) + 5), 5), channel.encode() + b':test')
                    self.assertEqual(await asyncio.wait_for(self.hits.get(), 5), channel)
                finally:
                    writer.close()
                    await writer.wait_closed()
            await self.send(host, 'END')
            await self.expect(host, 'CLOSED')
            await self.expect(controller, 'CLOSED')
