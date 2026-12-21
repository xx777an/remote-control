import asyncio
import shutil
import struct
import subprocess
import unittest
from unittest.mock import patch

import rtc_pairing as pairing
import test_clipboard_text as fixtures


class Admission(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.Trust.setUpClass.__func__(cls)

    async def asyncSetUp(self):
        self.opened = []
        self.requests = asyncio.Queue()
        self.answer = asyncio.Event()
        self.request_gone = asyncio.Event()
        self.decision = False
        self.password = '012345'
        self.video = None
        self.input_events = []

        async def decide(peer, password):
            if password is not None:
                return password == self.password
            self.requests.put_nowait(peer)
            try:
                await self.answer.wait()
                return self.decision
            finally:
                self.request_gone.set()

        async def application(rd, wr, peer):
            self.opened.append(peer)
            if self.video is None:
                wr.write(b'frame-fixture')
            else:
                wr.write(struct.pack('!I', len(self.video)) + self.video)
            await wr.drain()
            if self.video is not None:
                self.input_events.append(await asyncio.wait_for(rd.readexactly(8), 2))
                wr.write(b'ACK')
                await wr.drain()

        self.server = await pairing.listen('127.0.0.1', 0, self.configs['listen'],
            [self.pins['connect']], application, authorize=decide)
        self.addAsyncCleanup(self.close_server)
        self.addr = self.server.sockets[0].getsockname()

    async def close_server(self):
        self.server.close()
        await self.server.wait_closed()

    async def connect(self, password):
        return await pairing.connect(*self.addr, self.configs['connect'], 'clip.test',
            self.pins['listen'], authorization=(password,))

    async def consume(self, rd, wr):
        try:
            return await asyncio.wait_for(rd.readexactly(13), 2)
        finally:
            await pairing._close(wr)

    async def test_password_authorizes_only_when_current(self):
        with self.assertRaises(ConnectionError):
            await self.connect('654321')
        self.assertTrue(self.requests.empty())
        self.assertEqual(self.opened, [])
        self.assertEqual(await self.consume(*(await self.connect('012345'))), b'frame-fixture')
        self.password = '987654'
        with self.assertRaises(ConnectionError):
            await self.connect('012345')
        self.assertEqual(len(self.opened), 1)

    async def test_request_does_not_open_until_accepted(self):
        task = asyncio.create_task(self.connect(None))
        self.assertEqual(await asyncio.wait_for(self.requests.get(), 2), self.pins['connect'])
        self.assertFalse(task.done())
        self.assertEqual(self.opened, [])
        self.decision = True
        self.answer.set()
        self.assertEqual(await self.consume(*(await task)), b'frame-fixture')

    async def test_request_refused(self):
        self.answer.set()
        with self.assertRaises(ConnectionError):
            await self.connect(None)
        self.assertEqual(self.opened, [])

    async def test_cancelled_request_cannot_late_open(self):
        task = asyncio.create_task(self.connect(None))
        await asyncio.wait_for(self.requests.get(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(self.request_gone.wait(), 2)
        self.decision = True
        self.answer.set()
        self.assertEqual(self.opened, [])

    async def test_legacy_opener_cannot_bypass_authorization(self):
        with self.assertRaises(ConnectionError):
            await pairing.connect(*self.addr, self.configs['connect'], 'clip.test', self.pins['listen'])
        self.assertEqual(self.opened, [])

    async def test_expired_request_does_not_open(self):
        with patch.object(pairing, 'APPROVAL_TIMEOUT', 0.2):
            with self.assertRaises(ConnectionError):
                await self.connect(None)
        self.assertTrue(self.request_gone.is_set())
        self.decision = True
        self.answer.set()
        self.assertEqual(self.opened, [])

    async def test_application_bytes_before_approval_are_refused(self):
        rd, wr = await asyncio.open_connection(*self.addr,
            ssl=pairing._context(self.configs['connect'], server=False), server_hostname='clip.test')
        try:
            wr.write(pairing.AUTH_OPEN + b'A')
            await wr.drain()
            await asyncio.wait_for(self.requests.get(), 2)
            wr.write(b'not-yet-authorized')
            await wr.drain()
            self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
            self.assertTrue(self.request_gone.is_set())
            self.assertEqual(self.opened, [])
        finally:
            await pairing._close(wr)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required for synthetic video')
    async def test_approved_tls_carries_real_video_and_fixture_input(self):
        def ffmpeg(*args, data=None):
            return subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', *args],
                input=data, capture_output=True, check=True, timeout=10).stdout

        self.video = await asyncio.to_thread(ffmpeg, '-f', 'lavfi', '-i',
            'testsrc2=size=320x180:rate=12', '-frames:v', '6', '-an',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-f', 'h264', 'pipe:1')
        task = asyncio.create_task(self.connect(None))
        await asyncio.wait_for(self.requests.get(), 2)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.input_events, [])
        self.decision = True
        self.answer.set()
        rd, wr = await task
        try:
            async with asyncio.timeout(2):
                size, = struct.unpack('!I', await rd.readexactly(4))
                self.assertEqual(size, len(self.video))
                wire = await rd.readexactly(size)
                wr.write(struct.pack('!II', 5000, 5000))
                await wr.drain()
                self.assertEqual(await rd.readexactly(3), b'ACK')
            self.assertEqual(wire, self.video)
            self.assertEqual([struct.unpack('!II', b) for b in self.input_events], [(5000, 5000)])
            pixels = await asyncio.to_thread(ffmpeg, '-xerror', '-f', 'h264', '-i', 'pipe:0',
                '-fps_mode', 'passthrough', '-pix_fmt', 'gray', '-f', 'rawvideo', 'pipe:1', data=wire)
            frame_size = 320 * 180
            self.assertEqual(len(pixels), frame_size * 6)
            self.assertEqual(len({pixels[i:i + frame_size] for i in range(0, len(pixels), frame_size)}), 6)
        finally:
            await pairing._close(wr)
