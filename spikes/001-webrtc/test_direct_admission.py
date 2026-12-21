import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aiohttp import ClientSession, TCPConnector, WSServerHandshakeError, WSMsgType
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '004-desktop'))
from device_grants import DeviceGrants
from device_identity import DeviceIdentity
from windows_identity import WindowsIdentity
from direct_admission import admission_app, request_admission
from scoped_tls import scoped_listener


class DirectAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_listener_proves_identity_renews_ticket_and_revokes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            path = root / 'client.sqlite'
            viewer = WindowsIdentity(path)
            grants_path = root / 'host.sqlite'
            grants = DeviceGrants(grants_path)
            host = uuid4()
            identities = DeviceIdentity(grants, host)
            async with scoped_listener(admission_app(identities, grants), root, '127.0.0.1', '127.0.0.2', seconds=12) as (url, _, tls):
                async with ClientSession(base_url=url, connector=TCPConnector(ssl=tls, local_addr=('127.0.0.2', 0))) as client:
                    async def connect(ticket):
                        return await client.ws_connect('/fixture', headers={'Authorization': 'Bearer ' + ticket})
                    self.assertIsNone(await request_admission(client, viewer, host))
                    peer = identities.approve(viewer.public(), control=False)
                    self.assertIsNone(await request_admission(client, viewer, host, 'control'))
                    first = await request_admission(client, viewer, host)
                    async with await connect(first) as ws:
                        self.assertEqual(await ws.receive_str(timeout=2), 'view-only')
                        await ws.send_str('fixture:hello')
                        self.assertEqual(await ws.receive_str(timeout=2), 'fixture:ack')
                    with self.assertRaises(WSServerHandshakeError) as denied:
                        await connect(first)
                    self.assertEqual(denied.exception.status, 403)
                    second = await request_admission(client, WindowsIdentity(path), host)
                    self.assertNotEqual(first, second)
                    async with await connect(second) as ws:
                        self.assertEqual(await ws.receive_str(timeout=2), 'view-only')
                        pending = await request_admission(client, viewer, host)
                        DeviceGrants(grants_path).revoke(peer)
                        msg = await ws.receive(timeout=2)
                        self.assertEqual((msg.type, msg.data), (WSMsgType.CLOSE, 1008))
                        self.assertIsNone(await request_admission(client, viewer, host))
                    DeviceGrants(grants_path).grant(peer, control=False)
                    with self.assertRaises(WSServerHandshakeError) as denied:
                        await connect(pending)
                    self.assertEqual(denied.exception.status, 403)
                    replacement = await request_admission(client, viewer, host)
                    async with await connect(replacement) as ws:
                        self.assertEqual(await ws.receive_str(timeout=2), 'view-only')
