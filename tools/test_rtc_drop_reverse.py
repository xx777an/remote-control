import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import rtc_drop_reverse as rev


class ReverseWire(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, resolve, client, live=lambda: True):
        async def host(rd, wr):
            try:
                await rev.serve(rd, wr, resolve, live)
            finally:
                wr.close()
                await wr.wait_closed()
        async with await asyncio.start_server(host, '127.0.0.1', 0) as srv, asyncio.timeout(12):
            rd, wr = await asyncio.open_connection(*srv.sockets[0].getsockname())
            try:
                await client(rd, wr)
            finally:
                wr.close()
                await wr.wait_closed()

    async def test_offer_and_copy_are_separate(self):
        with TemporaryDirectory() as temp:
            p = Path(temp) / (chr(0x6d4b) + '.bin')
            content = b'only on demand' * 40000
            p.write_bytes(content)
            point = (0, 1920, 1080, 27, 118)
            called = []

            async def resolve(pos):
                called.append(pos)
                return (p,)

            async def client(rd, wr):
                offer = await rev.open_offer(rd, wr, point)
                self.assertEqual(offer.entries, ((p.name, len(content)),))
                self.assertEqual(await offer.read(0, 290000, 120000), content[290000:410000])
                self.assertEqual(await offer.read(0, 0, 13), content[:13])
                self.assertEqual(p.read_bytes(), content)

            await self.exchange(resolve, client)
            self.assertEqual(called, [point])

    async def test_no_offer_when_host_cannot_resolve(self):
        async def resolve(pos):
            return ()

        async def client(rd, wr):
            with self.assertRaises(ValueError):
                await rev.open_offer(rd, wr, (0, 100, 100, 11, 10))

        await self.exchange(resolve, client)

    async def test_empty_offer_final_grant_is_one_shot(self):
        with TemporaryDirectory() as temp:
            p = Path(temp) / 'empty'
            p.touch()

            async def client(rd, wr):
                offer = await rev.open_offer(rd, wr, (0, 100, 100, 11, 10))
                self.assertEqual(offer.entries, ((p.name, 0),))
                self.assertTrue(await offer.authorize_commit())
                self.assertFalse(await offer.authorize_commit())
                self.assertEqual(await rd.read(), b'')

            await self.exchange(lambda _: asyncio.sleep(0, result=(p,)), client)

    async def test_revoke_existing_offer(self):
        with TemporaryDirectory() as temp:
            p = Path(temp) / 'file.bin'
            p.write_bytes(b'abcd')
            valid = [True]

            async def resolve(_):
                return (p,)

            async def client(rd, wr):
                offer = await rev.open_offer(rd, wr, (0, 100, 100, 11, 10))
                valid[0] = False
                self.assertEqual(await offer.read(0, 0, 4), b'')

            await self.exchange(resolve, client, lambda: valid[0])

    async def test_revocation_after_last_range_wins_before_commit(self):
        with TemporaryDirectory() as temp:
            p = Path(temp) / 'file.bin'
            p.write_bytes(b'abcd')
            valid = True

            async def client(rd, wr):
                nonlocal valid
                offer = await rev.open_offer(rd, wr, (0, 100, 100, 11, 10))
                self.assertEqual(await offer.read(0, 0, 4), b'abcd')
                valid = False
                self.assertFalse(rd.at_eof())  # No client-visible disconnect yet.
                self.assertFalse(await offer.authorize_commit())
                self.assertEqual(await rd.read(), b'')

            await self.exchange(lambda _: asyncio.sleep(0, result=(p,)), client, lambda: valid)

    async def test_host_rejects_commit_for_another_generation(self):
        with TemporaryDirectory() as temp:
            p = Path(temp) / 'empty'
            p.touch()

            async def client(rd, wr):
                offer = await rev.open_offer(rd, wr, (0, 100, 100, 11, 10))
                body = rev.COMMIT.pack(b'C', offer.generation ^ 1)
                wr.write(rev.HEADER.pack(len(body)) + body)
                await wr.drain()
                self.assertEqual(await rd.read(), b'')

            await self.exchange(lambda _: asyncio.sleep(0, result=(p,)), client)

    async def test_controller_rejects_wrong_or_missing_grant(self):
        for response in (b'', b'wrong', rev.COMMIT.pack(b'G', 2), rev.COMMIT.pack(b'C', 1)):
            with self.subTest(response=response):
                received = asyncio.get_running_loop().create_future()

                async def host(rd, wr):
                    try:
                        size, = rev.HEADER.unpack(await rd.readexactly(rev.HEADER.size))
                        received.set_result(await rd.readexactly(size))
                        if response:
                            wr.write(rev.HEADER.pack(rev.COMMIT.size) + response)
                            await wr.drain()
                    finally:
                        wr.close()
                        await wr.wait_closed()

                async with await asyncio.start_server(host, '127.0.0.1', 0) as srv, asyncio.timeout(7):
                    rd, wr = await asyncio.open_connection(*srv.sockets[0].getsockname())
                    try:
                        offer = rev.RemoteOffer(rd, wr, 1, (('empty', 0),))
                        self.assertFalse(await offer.authorize_commit())
                        self.assertEqual(await received, rev.COMMIT.pack(b'C', 1))
                        self.assertFalse(await offer.authorize_commit())
                    finally:
                        wr.close()
                        await wr.wait_closed()

    async def test_no_grant_times_out_even_if_peer_stays_connected(self):
        request_seen = asyncio.Event()

        async def host(rd, wr):
            try:
                await rd.readexactly(rev.HEADER.size + rev.COMMIT.size)
                request_seen.set()
                await rd.read()
            finally:
                wr.close()
                await wr.wait_closed()

        async with await asyncio.start_server(host, '127.0.0.1', 0) as srv, asyncio.timeout(8):
            rd, wr = await asyncio.open_connection(*srv.sockets[0].getsockname())
            try:
                offer = rev.RemoteOffer(rd, wr, 1, (('empty', 0),))
                self.assertFalse(await offer.authorize_commit())
                self.assertTrue(request_seen.is_set())
                self.assertFalse(rd.at_eof())
            finally:
                wr.close()
                await wr.wait_closed()
