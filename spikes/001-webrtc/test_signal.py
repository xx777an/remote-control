import asyncio
import unittest
from aiohttp.test_utils import AioHTTPTestCase
from aiohttp import WSMsgType
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from signal_server import create_app


class SignalTests(AioHTTPTestCase):
    async def get_application(self):
        return create_app('test-token')

    async def test_no_token_is_denied(self):
        resp = await self.client.get('/signal?role=host')
        self.assertEqual(resp.status, 403)

    async def test_peers_exchange_signals(self):
        async with self.client.ws_connect('/signal?role=host&token=test-token') as host:
            self.assertEqual(await host.receive_json(timeout=2), {'type': 'waiting'})
            async with self.client.ws_connect('/signal?role=viewer&token=test-token') as viewer:
                self.assertEqual(await host.receive_json(timeout=2), {'type': 'ready'})
                self.assertEqual(await viewer.receive_json(timeout=2), {'type': 'ready'})
                offer = {'type': 'offer', 'sdp': 'test-offer'}
                await host.send_json(offer)
                self.assertEqual(await viewer.receive_json(timeout=2), offer)
                answer = {'type': 'answer', 'sdp': 'test-answer'}
                await viewer.send_json(answer)
                self.assertEqual(await host.receive_json(timeout=2), answer)
            self.assertEqual(await host.receive_json(timeout=2), {'type': 'peer-left'})

    async def test_duplicate_role_is_denied(self):
        async with self.client.ws_connect('/signal?role=host&token=test-token') as host:
            self.assertEqual(await host.receive_json(timeout=2), {'type': 'waiting'})
            resp = await self.client.get('/signal?role=host&token=test-token')
            self.assertEqual(resp.status, 409)


class SignalShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_host_receives_close_when_listener_shuts_down(self):
        server = TestServer(create_app('test-token'))
        await server.start_server()
        try:
            async with ClientSession() as client:
                async with client.ws_connect(server.make_url('/signal?role=host&token=test-token')) as host:
                    self.assertEqual(await host.receive_json(timeout=2), {'type': 'waiting'})
                    async with asyncio.TaskGroup() as tasks:
                        tasks.create_task(asyncio.wait_for(server.close(), 3))
                        msg = await host.receive(timeout=2)
                        self.assertEqual((msg.type, msg.data), (WSMsgType.CLOSE, 1001))
        finally:
            await server.close()


if __name__ == '__main__':
    unittest.main()
