import asyncio
import socket
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aiohttp import ClientConnectorCertificateError, ClientSession
from aiohttp.test_utils import TestServer

from test_device_proof_http import DeviceGrants, DeviceIdentity, WindowsIdentity
from device_proof_http import proof_app, prove
from device_proof_tls import fixture_tls, open_proof_client, serve_proof_fixture
from device_proof_worker import prove_in_process


class ProofTlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_viewer_process_uses_persisted_key_then_respects_revocation(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = root / 'client.sqlite'
            device = WindowsIdentity(path)
            host_id = uuid4()
            grants = DeviceGrants(root / 'host.sqlite')
            identity = DeviceIdentity(grants, host_id)
            peer = identity.approve(device.public(), control=False)
            accepted = asyncio.Queue(maxsize=1)
            async with serve_proof_fixture(proof_app(identity, accepted), root / 'tls') as (url, ca):
                self.assertTrue(await prove_in_process(path, url, ca, host_id, 'view'))
                self.assertEqual(accepted.get_nowait().peer, peer)
                grants.revoke(peer)
                self.assertFalse(await prove_in_process(path, url, ca, host_id, 'view'))
                self.assertTrue(accepted.empty())

    async def test_wrong_ca_and_hostname_denied_before_challenge(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            device = WindowsIdentity(root / 'client.sqlite')
            host_id = uuid4()
            identity = DeviceIdentity(DeviceGrants(root / 'host.sqlite'), host_id)
            identity.approve(device.public(), control=False)
            accepted = asyncio.Queue(maxsize=1)
            server_tls, expected_ca = fixture_tls(root / 'expected')
            _, wrong_ca = fixture_tls(root / 'wrong')
            async with TestServer(proof_app(identity, accepted)) as server:
                # A plain HTTP copy must not expose the proof routes.
                async with ClientSession() as direct:
                    async with direct.post(server.make_url('/challenge'),
                                           json={'public': device.public().hex(), 'scope': 'view'}) as reply:
                        self.assertEqual(reply.status, 403)
            server = TestServer(proof_app(identity, accepted), scheme='https')
            await server.start_server(ssl=server_tls)
            try:
                url = server.make_url('/')
                with self.assertRaises(ClientConnectorCertificateError):
                    async with open_proof_client(url, wrong_ca) as client:
                        await prove(client, device, host_id, 'view')
                with self.assertRaises(ClientConnectorCertificateError):
                    async with open_proof_client(url.with_host('localhost'), expected_ca) as client:
                        await prove(client, device, host_id, 'view')
                self.assertTrue(accepted.empty())
                async with open_proof_client(url, expected_ca) as client:
                    self.assertTrue(await prove(client, device, host_id, 'view'))
                self.assertEqual(accepted.get_nowait().scope, 'view')
                with self.assertRaises(ValueError):
                    async with open_proof_client(url.with_scheme('http'), expected_ca):
                        self.fail('plaintext client opened')
            finally:
                await server.close()
            with socket.socket() as sock:
                sock.settimeout(1)
                self.assertNotEqual(sock.connect_ex(('127.0.0.1', url.port)), 0)
