import asyncio
import secrets
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from aiohttp import ClientSession, WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestServer

from device_proof_tls import open_proof_client, serve_proof_fixture
from test_device_proof_http import DeviceGrants, DeviceIdentity, WindowsIdentity
from device_proof_http import proof_app
from device_proof_worker import prove_in_process
from signal_server import create_app


class SecureSignalTests(unittest.IsolatedAsyncioTestCase):
    async def test_secure_scoped_signal_closes_idle_viewer_on_revoke(self):
        host_ticket, view_ticket = (secrets.token_urlsafe(24) for _ in range(2))
        async with TestServer(create_app(host_ticket, require_tls=True)) as plain, ClientSession() as session:
            with self.assertRaises(WSServerHandshakeError) as error:
                await session.ws_connect(plain.make_url('/signal'), params={'role': 'host', 'token': host_ticket})
            self.assertEqual(error.exception.status, 403)
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            device_path, grants_path = root / 'device.sqlite', root / 'grants.sqlite'
            grants = DeviceGrants(grants_path)
            host_id = uuid4()
            identity = DeviceIdentity(grants, host_id)
            peer = identity.approve(WindowsIdentity(device_path).public(), control=False)
            accepted = asyncio.Queue(maxsize=1)
            async with serve_proof_fixture(proof_app(identity, accepted), root / 'proof-tls') as (url, ca):
                self.assertTrue(await prove_in_process(device_path, url, ca, host_id, 'view'))
                lease = accepted.get_nowait()
            app = create_app(host_ticket, viewer_ticket=view_ticket, viewer_control=lease.scope == 'control',
                             viewer_allowed=lambda: grants.current(lease), require_tls=True)
            async with (serve_proof_fixture(app, root / 'signal-tls') as (url, ca),
                        open_proof_client(url, ca) as client):
                origin = str(url.origin())
                viewer_params = {'role': 'viewer', 'token': view_ticket}
                host_params = {'role': 'host', 'token': host_ticket}
                for params, supplied_origin in ((viewer_params, 'https://wrong.invalid'),
                                                (viewer_params, None), (host_params | {'role': 'viewer'}, origin)):
                    with self.assertRaises(WSServerHandshakeError) as error:
                        await client.ws_connect('/signal', params=params, origin=supplied_origin)
                    self.assertEqual(error.exception.status, 403)
                async with client.ws_connect('/signal', params=host_params, origin=origin) as host:
                    self.assertEqual(await host.receive_json(timeout=2), {'type': 'waiting'})
                    async with client.ws_connect('/signal', params=viewer_params, origin=origin) as viewer:
                        ready = {'type': 'ready', 'control': False}
                        self.assertEqual(await host.receive_json(timeout=2), ready)
                        self.assertEqual(await viewer.receive_json(timeout=2), ready)
                        offer = {'type': 'offer', 'sdp': 'fixture-only-offer'}
                        await host.send_json(offer)
                        self.assertEqual(await viewer.receive_json(timeout=2), offer)
                        DeviceGrants(grants_path).revoke(peer)
                        DeviceGrants(grants_path).grant(peer, control=False)
                        closed = await viewer.receive(timeout=2)
                        self.assertEqual((closed.type, closed.data), (WSMsgType.CLOSE, 1008))
                        self.assertEqual(await host.receive_json(timeout=2), {'type': 'peer-left'})
                    with self.assertRaises(WSServerHandshakeError) as error:
                        await client.ws_connect('/signal', params=viewer_params, origin=origin)
                    self.assertEqual(error.exception.status, 403)
