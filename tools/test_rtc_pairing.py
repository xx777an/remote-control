import asyncio
import ssl
import unittest

import test_clipboard_text as fixtures

try:
    import rtc_pairing as pairing
except ModuleNotFoundError as exc:
    if exc.name != 'rtc_pairing':
        raise
    pairing = None


class Pairing(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # Reuse the existing ephemeral CA fixture, never daily device keys.
        fixtures.Trust.setUpClass.__func__(cls)

    async def start(self, pins):
        self.entered = []

        async def application(rd, wr, pin):
            self.entered.append(pin)
            self.assertEqual(await rd.readexactly(4), b'ping')
            wr.write(b'pong')
            await wr.drain()

        self.server = await pairing.listen('127.0.0.1', 0, self.configs['listen'], pins, application)
        self.addCleanup(self.server.close)
        self.addAsyncCleanup(self.close_server)
        self.addr = self.server.sockets[0].getsockname()

    async def close_server(self):
        self.server.close()
        await self.server.wait_closed()

    async def connect(self, pin):
        return await pairing.connect(*self.addr, self.configs['connect'], 'clip.test', pin)

    async def asyncSetUp(self):
        self.assertIsNotNone(pairing, 'S9.1 admission module is not implemented')

    async def test_paired_devices_exchange_application_data(self):
        await self.start([self.pins['connect']])
        rd, wr = await self.connect(self.pins['listen'])
        try:
            wr.write(b'ping')
            await wr.drain()
            self.assertEqual(await asyncio.wait_for(rd.readexactly(4), 2), b'pong')
        finally:
            wr.close()
            await wr.wait_closed()
        self.assertEqual(self.entered, [self.pins['connect']])

    async def test_ca_valid_but_unpaired_device_is_rejected_by_host(self):
        await self.start(['0' * 64])
        with self.assertRaises(OSError):
            await self.connect(self.pins['listen'])
        self.assertEqual(self.entered, [])

    async def test_wrong_host_pin_does_not_open_application(self):
        await self.start([self.pins['connect']])
        with self.assertRaises(ssl.SSLError):
            await self.connect('0' * 64)
        self.assertEqual(self.entered, [])

    async def test_plaintext_is_not_an_application_session(self):
        await self.start([self.pins['connect']])
        rd, wr = await asyncio.open_connection(*self.addr)
        try:
            wr.write(b'GET / HTTP/1.0' + bytes([13, 10, 13, 10]))
            await wr.drain()
            try:
                self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
            except ConnectionResetError:
                pass
        finally:
            wr.close()
            try:
                await wr.wait_closed()
            except ConnectionResetError:
                pass
        self.assertEqual(self.entered, [])

    async def test_missing_or_malformed_pairing_is_not_usable(self):
        for pins in ([], ['invalid'], [None], self.pins['connect']):
            with self.subTest(pins=pins), self.assertRaises((TypeError, ValueError)):
                await self.start(pins)

