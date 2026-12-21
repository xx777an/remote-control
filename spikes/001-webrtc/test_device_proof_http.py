import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '004-desktop'))
from device_grants import DeviceGrants
from device_identity import DeviceIdentity
from windows_identity import WindowsIdentity
from device_proof_http import proof_app, prove
from device_proof_tls import open_proof_client, serve_proof_fixture


class ProofHttpTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_approved_scope_reaches_host_over_http(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            grants = DeviceGrants(root / 'grants.sqlite')
            host_id = uuid4()
            identity = DeviceIdentity(grants, host_id)
            device = WindowsIdentity(root / 'client.sqlite')
            accepted = asyncio.Queue(maxsize=1)
            async with (serve_proof_fixture(proof_app(identity, accepted), root / 'tls') as (url, ca),
                        open_proof_client(url, ca) as client):
                self.assertFalse(await prove(client, device, host_id, 'view'))
                peer = identity.approve(device.public(), control=False)
                self.assertFalse(await prove(client, device, host_id, 'control'))
                self.assertFalse(await prove(client, device, uuid4(), 'view'))
                self.assertTrue(await prove(client, device, host_id, 'view'))
                lease = accepted.get_nowait()
                self.assertEqual((lease.peer, lease.scope), (peer, 'view'))
                response = await client.post('/challenge', json={'public': device.public().hex(), 'scope': 'view'})
                challenge = (await response.json())['challenge']
                body = {'challenge': challenge, 'signature': device.sign(bytes.fromhex(challenge)).hex()}
                grants.revoke(peer)
                grants.grant(peer, control=False)
                self.assertEqual((await client.post('/proof', json=body)).status, 403)
                self.assertTrue(accepted.empty())
                self.assertTrue(await prove(client, device, host_id, 'view'))
                self.assertNotEqual(accepted.get_nowait(), lease)
                response = await client.post('/challenge', json={'public': device.public().hex(), 'scope': 'view'})
                challenge = (await response.json())['challenge']
                body = {'challenge': challenge, 'signature': device.sign(bytes.fromhex(challenge)).hex()}
                self.assertEqual((await client.post('/proof', json=body)).status, 204)
                self.assertEqual((await client.post('/proof', json=body)).status, 403)
                self.assertEqual((await client.post('/challenge', data='x' * 2048)).status, 413)
