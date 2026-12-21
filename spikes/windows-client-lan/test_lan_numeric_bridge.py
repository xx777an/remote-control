"""Exercise real loopback IPC sockets without a desktop or LAN side effects."""
import asyncio
from contextlib import suppress
import unittest


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_shot_loopback_rendezvous_never_returns_a_secret_to_an_unproven_socket(self):
        from lan_numeric_bridge import rendezvous

        async def go_worker(announcement):
            self.assertSetEqual(set(announcement), {'port', 'a', 'b'})
            port = announcement['port']
            a, b = [bytes.fromhex(announcement[k]) for k in ('a', 'b')]
            self.assertEqual(len(a), 32)
            self.assertEqual(len(b), 32)
            self.assertNotEqual(a, b)
            bad, bw = await asyncio.open_connection('127.0.0.1', port)
            try:
                bw.write(bytes(x ^ 1 for x in a))
                await bw.drain()
                with suppress(ConnectionResetError):
                    self.assertEqual(await asyncio.wait_for(bad.read(), 1), b'')
            finally:
                bw.close()
                with suppress(OSError):
                    await bw.wait_closed()
            rd, wr = await asyncio.open_connection('127.0.0.1', port)
            try:
                wr.write(a + b'fixture business bytes')
                await wr.drain()
                self.assertEqual(await rd.readexactly(32), b)
                self.assertEqual(await rd.readexactly(6), b'answer')
                self.assertEqual(await rd.read(), b'')
            finally:
                wr.close()
                await wr.wait_closed()
            with self.assertRaises(OSError):
                await asyncio.open_connection('127.0.0.1', port)

        worker = None

        async def announce(args):
            nonlocal worker
            worker = asyncio.create_task(go_worker(args))

        async with asyncio.timeout(5):
            rd, wr = await rendezvous(announce, lambda: True, timeout=2)
            try:
                self.assertEqual(await rd.readexactly(22), b'fixture business bytes')
                wr.write(b'answer')
                await wr.drain()
            finally:
                wr.close()
                await wr.wait_closed()
            await worker

    async def test_revoke_before_authentication_closes_rendezvous_without_leaking_receipt(self):
        from lan_numeric_bridge import rendezvous
        observed = asyncio.Future()
        live = True

        async def announce(args):
            observed.set_result(args)

        task = asyncio.create_task(rendezvous(announce, lambda: live, timeout=2))
        args = await observed
        rd, wr = await asyncio.open_connection('127.0.0.1', args['port'])
        live = False
        try:
            wr.write(bytes.fromhex(args['a']))
            await wr.drain()
            with suppress(ConnectionResetError):
                self.assertEqual(await asyncio.wait_for(rd.read(), 1), b'')
        finally:
            wr.close()
            with suppress(OSError):
                await wr.wait_closed()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        with self.assertRaises(OSError):
            await asyncio.open_connection('127.0.0.1', args['port'])
