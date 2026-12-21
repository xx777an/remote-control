import asyncio
import socket
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientConnectionError, ClientSession, TCPConnector, web

from scoped_tls import scoped_listener


class ScopedTlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_pinned_peer_with_client_cert_and_listener_expires(self):
        seen = []

        async def fixed(request):
            seen.append(True)
            return web.Response(text='fixture')

        app = web.Application()
        app.router.add_get('/fixture', fixed)
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, 'explicit opt-in'):
                async with scoped_listener(app, Path(work), '192.168.6.2', '192.168.6.3'):
                    self.fail('physical listener unexpectedly started')
            async with scoped_listener(app, Path(work), '127.0.0.1', '127.0.0.2', seconds=3) as (url, trust, client_cert):
                async def get(context, ip):
                    async with ClientSession(connector=TCPConnector(ssl=context, local_addr=(ip, 0))) as client:
                        async with client.get(url / 'fixture', allow_redirects=False) as response:
                            return response.status, await response.text()

                with self.assertRaises(ClientConnectionError):
                    await get(trust, '127.0.0.2')
                self.assertEqual((await get(client_cert, '127.0.0.1'))[0], 403)
                self.assertEqual(await get(client_cert, '127.0.0.2'), (200, 'fixture'))
                self.assertEqual(seen, [True])
                await asyncio.sleep(3.1)
                with self.assertRaises(ClientConnectionError):
                    await get(client_cert, '127.0.0.2')
            self.assertFalse((Path(work) / 'client-tls' / 'key.pem').exists())
            with socket.socket() as sock:
                sock.settimeout(1)
                self.assertNotEqual(sock.connect_ex(('127.0.0.1', url.port)), 0)
