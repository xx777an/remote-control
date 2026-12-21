import asyncio
import hashlib
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import clipboard_session as clipboard
import rtc_drop_session as session
import test_clipboard_text


class DropSession(unittest.IsolatedAsyncioTestCase):
    async def pair(self, resolver, controller, *, enabled=lambda: True):
        ended = asyncio.get_running_loop().create_future()

        async def host(rd, wr):
            try:
                await session.host_transfer(rd, wr, resolver, enabled)
            except (OSError, EOFError, ValueError) as error:
                ended.set_exception(error)
            else:
                ended.set_result(None)
            finally:
                wr.close()
                await wr.wait_closed()

        async with await asyncio.start_server(host, '127.0.0.1', 0) as server:
            rd, wr = await asyncio.open_connection(*server.sockets[0].getsockname())
            try:
                result = await controller(rd, wr)
                await asyncio.wait_for(ended, 5)
                return result
            finally:
                wr.close()
                await wr.wait_closed()

    async def test_offer_acceptance_and_copy(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            dest = root / 'drop-target'
            dest.mkdir()
            content = b'abcd' * 140000
            src = root / '中文.bin'
            src.write_bytes(content)
            point = (1, 1920, 1080, 123, 456)
            calls = []

            async def resolve(actual):
                self.assertEqual(actual, point)
                self.assertFalse(list(dest.iterdir()))
                calls.append('resolve')
                return dest

            async def send(rd, wr):
                return await session.controller_transfer(rd, wr, point, (src,))

            self.assertTrue(await self.pair(resolve, send))
            self.assertEqual(calls, ['resolve'])
            self.assertEqual((dest/src.name).read_bytes(), content)
            self.assertEqual(src.read_bytes(), content)

    async def test_destination_rejected_without_body(self):
        async def resolve(point):
            return None

        async def offer(rd, wr):
            await session.send(wr, ('drop', 7, (0, 20, 20, 1, 1), (('a.txt', 3),)))
            self.assertEqual(await session.receive(rd, 'drop'), ('result', 7, False))
            self.assertEqual(await rd.read(), b'')

        await self.pair(resolve, offer)

    async def test_authorization_revoked_before_publish(self):
        enabled = [True]
        with TemporaryDirectory() as temp:
            dest = Path(temp)

            async def resolve(point):
                return dest

            async def offer(rd, wr):
                await session.send(wr, ('drop', 7, (0, 20, 20, 1, 1), (('a.txt', 3),)))
                self.assertEqual(await session.receive(rd, 'file'), ('read', 7, 0, 0, 3))
                enabled[0] = False
                await session.send(wr, ('data', 7, 0, 0, b'abc'))
                self.assertEqual(await session.receive(rd, 'drop'), ('result', 7, False))

            await self.pair(resolve, offer, enabled=lambda: enabled[0])
            self.assertEqual(list(dest.iterdir()), [])

    async def test_resumable_batch_rolls_back_earlier_rename_on_collision(self):
        with TemporaryDirectory() as temp:
            dest = Path(temp)
            staged = session.drop.StagedDrop(dest, (('first', 0), ('second', 3)))
            try:
                staged.append(b'new')
                (dest/'second').write_bytes(b'existing')
                with self.assertRaises(OSError):
                    staged.publish()
            finally:
                staged.close()
            self.assertEqual({p.name for p in dest.iterdir()}, {'second'})
            self.assertEqual((dest/'second').read_bytes(), b'existing')


@unittest.skipUnless(shutil.which('openssl'), 'openssl needed for pinned TLS fixture')
class DropLease(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        test_clipboard_text.Trust.setUpClass.__func__(cls)

    @unittest.skipUnless(os.environ.get('RTC_S71_NATIVE') == '1', 'opt-in 1 GiB private Win32 fixture')
    async def test_native_forward_drop_resumes_one_gib_and_replays_lost_receipt(self):
        from check_rtc_drop_lan import build, SCRATCH

        with TemporaryDirectory(prefix='s71-native-', dir=SCRATCH) as temp:
            root = Path(temp)
            await asyncio.to_thread(build, root)
            dlls = list((SCRATCH/'ffm/ffmpeg-master-latest-win64-gpl-shared/bin').glob('*.dll'))
            self.assertTrue(dlls, 'missing FFmpeg DLLs for native fixture')
            for dll in dlls:
                shutil.copyfile(dll, root/dll.name)
            mailbox, dest = root / 'mailbox', root / 'target'
            mailbox.mkdir()
            dest.mkdir()
            source = root / 'resume.bin'
            mib = 2**20
            size = 1024*mib
            block = bytes(range(256)) * (mib//256)
            with source.open('wb') as out:
                for i in range(1024):
                    out.write(i.to_bytes(4, 'little') + block[4:])
            with source.open('rb') as stream:
                expected = hashlib.file_digest(stream, 'sha256').hexdigest()

            listen = SimpleNamespace(**vars(self.configs['listen']), address='127.0.0.1', port=0,
                peer_pin=self.pins['connect'], files=True, drop_shell='fixture')
            real_start, real_send = asyncio.start_server, session.send
            started = asyncio.get_running_loop().create_future()
            notices = asyncio.Queue()
            offsets, points, cuts = [], [], []
            sent = 0
            checkpoint = 32*mib

            async def start(*args, **kwargs):
                server = await real_start(*args, **kwargs)
                started.set_result(server.sockets[0].getsockname()[1])
                return server

            async def sync(rd, *_):
                await rd.read()

            async def resolve(_, point):
                points.append(point)
                return dest

            async def send(wr, value):
                nonlocal sent
                kind = value[0]
                if kind == 'read':
                    offsets.append(value[3])
                    if value[3] == checkpoint and not cuts:
                        self.assertFalse((dest/source.name).exists())
                        part, = dest.iterdir()
                        self.assertEqual(part.stat().st_size, checkpoint)
                        cuts.append('body')
                        wr.transport.abort()
                        return
                elif kind == 'data':
                    sent += len(value[4])
                elif kind == 'result' and value[2] and cuts == ['body']:
                    self.assertTrue((dest/source.name).is_file())
                    cuts.append('receipt')
                    wr.transport.abort()
                    return
                await real_send(wr, value)

            with patch.object(asyncio, 'start_server', start), patch.object(clipboard, 'synchronize', sync), \
                    patch.object(clipboard, 'status', notices.put_nowait), patch.object(session, 'send', send), \
                    patch.object(session, 'resolve_on_host', resolve):
                listener = asyncio.create_task(clipboard.listener(listen))
                controller = None
                try:
                    port = await asyncio.wait_for(started, 5)
                    cfg = SimpleNamespace(**vars(self.configs['connect']), address=listen.address, port=port,
                        files=True, server_name='clip.test', peer_pin=self.pins['listen'])
                    controller = asyncio.create_task(clipboard.connect(cfg, mailbox=mailbox))
                    async with asyncio.timeout(8):
                        while not (mailbox / 'ready').exists():
                            if controller.done():
                                controller.result()
                                self.fail('controller closed before creating mailbox ready file')
                            await asyncio.sleep(.02)
                    point = (0, 1920, 1080, 960, 540)
                    worker = await asyncio.create_subprocess_exec(str(root/'event.exe'), *map(str, point),
                        'blank', str(source), env=dict(os.environ, RTC_DROP_MAILBOX=str(mailbox)))
                    try:
                        rc = await asyncio.wait_for(worker.wait(), 8)
                        self.assertEqual(rc, 0, f'native fixture exit {rc & 0xffffffff:#x}')
                    finally:
                        if worker.returncode is None:
                            worker.kill()
                            await worker.wait()
                    async with asyncio.timeout(180):
                        while not (notice := await notices.get()).startswith('DROP_'):
                            pass
                    self.assertEqual(notice, 'DROP_COPIED')
                    self.assertEqual(cuts, ['body', 'receipt'])
                    self.assertEqual(points, [point])
                    self.assertEqual(offsets.count(checkpoint), 2)
                    self.assertEqual(offsets.count(0), 1)
                    self.assertEqual(sent, size)
                    self.assertEqual(list(dest.iterdir()), [dest/source.name])
                    for path in (source, dest/source.name):
                        with path.open('rb') as stream:
                            self.assertEqual(hashlib.file_digest(stream, 'sha256').hexdigest(), expected)
                    print(f'S71_NATIVE_PASS resumed_at={checkpoint} sent={sent} sha256={expected}', flush=True)
                finally:
                    if controller is not None:
                        controller.cancel()
                        await asyncio.gather(controller, return_exceptions=True)
                    listener.cancel()
                    await asyncio.gather(listener, return_exceptions=True)
                self.assertEqual(list(mailbox.iterdir()), [])

    async def test_tls_drop_requires_current_viewer_token(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / 'target'
            target.mkdir()
            source = root / 'test.bin'
            source.write_bytes(b'content' * 100000)
            offsets = []
            resolved = []
            real_send = session.send
            cut_partial = False

            async def interrupt(wr, value):
                nonlocal cut_partial
                if value[0] == 'read':
                    offsets.append(value[3])
                    if len(offsets) == 2:
                        self.assertEqual(list(target.glob(source.name)), [])
                        wr.transport.abort()
                        return
                elif value[0] == 'data' and value[3] == session.wire.CHUNK and not cut_partial:
                    cut_partial = True
                    body = session.wire.encode(value)
                    wr.write(session.HEADER.pack(len(body)) + body[:len(body)//2])
                    await wr.drain()
                    wr.transport.abort()
                    return
                return await real_send(wr, value)
            listen = SimpleNamespace(**vars(self.configs['listen']), address='127.0.0.1', port=0,
                peer_pin=self.pins['connect'], files=True, drop_shell='fixture')
            started = asyncio.get_running_loop().create_future()
            real_start = asyncio.start_server

            async def start(*args, **kwargs):
                server = await real_start(*args, **kwargs)
                started.set_result(server.sockets[0].getsockname()[1])
                return server

            async def sync(rd, *_):
                await rd.read()

            async def resolve(helper, point):
                self.assertEqual(helper, 'fixture')
                self.assertEqual(point, (0, 1920, 1080, 960, 540))
                resolved.append(point)
                return target

            with patch.object(asyncio, 'start_server', start), patch.object(clipboard, 'synchronize', sync), \
                    patch.object(session, 'resolve_on_host', resolve):
                host = asyncio.create_task(clipboard.listener(listen))
                wr = None
                try:
                    port = await asyncio.wait_for(started, 3)
                    cfg = SimpleNamespace(**vars(self.configs['connect']), address=listen.address, port=port,
                        server_name='clip.test', peer_pin=self.pins['listen'])
                    point = (0, 1920, 1080, 960, 540)
                    with self.assertRaises(EOFError):
                        await session.connect(cfg, point, (source,), bytes(32))
                    rd, wr = await asyncio.open_connection(cfg.address, cfg.port,
                        ssl=clipboard.clip.tls_context(cfg), server_hostname=cfg.server_name)
                    wr.write(clipboard.DROP_SYNC)
                    await wr.drain()
                    self.assertEqual(await rd.readexactly(1), clipboard.FILE_READY)
                    token = await rd.readexactly(clipboard.DROP_TOKEN_LEN)
                    wrong = bytes([token[0] ^ 1]) + token[1:]
                    with self.assertRaises(EOFError):
                        await session.connect(cfg, point, (source,), wrong)
                    self.assertEqual(list(target.iterdir()), [])
                    with patch.object(session, 'send', interrupt):
                        self.assertTrue(await session.connect(cfg, point, (source,), token))
                    self.assertEqual(resolved, [point])
                    self.assertTrue(cut_partial)
                    self.assertEqual(offsets[:4], [0] + [session.wire.CHUNK]*3)
                    self.assertEqual((target/source.name).read_bytes(), source.read_bytes())
                    self.assertFalse(await session.connect(cfg, point, (source,), token))
                    legacy = root/'legacy.bin'
                    legacy.write_bytes(b'legacy compatibility')
                    # The running listener captured its allowed modes at startup.
                    with patch.object(session, 'RESUME_MODE', b'Z'):
                        self.assertTrue(await session.connect(cfg, point, (legacy,), token))
                    self.assertEqual((target/legacy.name).read_bytes(), legacy.read_bytes())
                    entries = (('abandoned.bin', 2*session.wire.CHUNK),)
                    async with session.auxiliary(cfg, token, session.RESUME_MODE, session.RESUME_READY) as (ar, aw):
                        await session.send(aw, ('drop', 7, point, entries))
                        self.assertEqual(await session.receive(ar, 'file'), ('read', 7, 0, 0, session.wire.CHUNK))
                        await session.send(aw, ('data', 7, 0, 0, b'\0' * session.wire.CHUNK))
                        self.assertEqual(await session.receive(ar, 'file'),
                            ('read', 7, 0, session.wire.CHUNK, session.wire.CHUNK))
                    self.assertEqual(len(list(target.glob('.rtc-drop-*.part'))), 1)
                    await clipboard.close(wr)
                    wr = None
                    async with asyncio.timeout(3):
                        while list(target.glob('.rtc-drop-*.part')):
                            await asyncio.sleep(.02)
                    self.assertFalse((target/'abandoned.bin').exists())
                    with self.assertRaises(EOFError):
                        await session.connect(cfg, point, (source,), token)
                finally:
                    if wr:
                        await clipboard.close(wr)
                    host.cancel()
                    await asyncio.gather(host, return_exceptions=True)
