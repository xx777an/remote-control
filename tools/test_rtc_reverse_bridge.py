import asyncio
import ctypes
import os
import shutil
import socket
import struct
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import clipboard_session as clipboard
import rtc_drop as drop
import rtc_drop_reverse as reverse
import rtc_drop_session as drop_session
import test_clipboard_text

POINT = (0, 1920, 1080, 17, 29)
INTENT = struct.Struct('<Q7I')
RELEASE = struct.Struct('<Iii')


def publish(path, content):
    stage = path.with_suffix('.fixture')
    stage.write_bytes(content)
    stage.replace(path)


async def take(path):
    async with asyncio.timeout(5):
        while not path.exists():
            await asyncio.sleep(.01)
        data = path.read_bytes()
        path.unlink()
        return data


@unittest.skipUnless(shutil.which('openssl'), 'openssl needed for pinned TLS fixture')
class ReverseBridge(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        test_clipboard_text.Trust.setUpClass.__func__(cls)

    async def test_denied_final_grant_leaves_no_files_or_staging(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mailbox = root / 'mailbox'
            mailbox.mkdir()
            target = root / 'target'
            target.mkdir()
            saw_staged = []

            async def authorize():
                staged = list(target.iterdir())
                saw_staged.extend(p.name for p in staged)
                self.assertTrue(all(p.suffix == '.part' for p in staged))
                return False

            async def read(*_):
                self.fail('empty files must not issue range requests')

            with self.assertRaisesRegex(ValueError, 'commit not authorized'):
                await reverse.receive_release(mailbox, target, [('a', 0), ('b', 0)],
                                              read, lambda: True, authorize, lambda: True)
            self.assertEqual(len(saw_staged), 2)
            self.assertEqual(list(target.iterdir()), [])
            self.assertCountEqual(root.iterdir(), [target, mailbox])

    async def test_late_conflict_rolls_back_only_our_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.mkdir()

            async def read(index, offset, count):
                if index == 1:
                    (target / 'second').write_bytes(b'foreign')
                return b'x' * count

            async def authorize():
                return True

            with self.assertRaises(FileExistsError):
                await reverse.receive_release(root, target, [('first', 1), ('second', 1)],
                                              read, lambda: True, authorize, lambda: True)
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, {'second': b'foreign'})
            self.assertEqual(list(root.iterdir()), [target])

    async def test_local_release_replaced_while_awaiting_grant_rolls_back(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.mkdir()
            current = True

            async def authorize():
                nonlocal current
                current = False
                return True

            async def read(*_):
                self.fail('empty files do not use range reads')

            with self.assertRaisesRegex(ValueError, 'release expired'):
                await reverse.receive_release(root / 'mailbox', target, [('empty', 0)],
                                              read, lambda: True, authorize, lambda: current)
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(list(root.iterdir()), [target])

    async def test_pinned_drag_requires_host_opt_in(self):
        real_start = asyncio.start_server

        async def sync(rd, *_):
            await rd.read()

        for setting, allowed in (({}, False), ({'drop_pinned': False}, False),
                                 ({'drop_pinned': 1}, False), ({'drop_pinned': True}, True)):
            with self.subTest(setting=setting):
                cfg = SimpleNamespace(**vars(self.configs['listen']), address='127.0.0.1', port=0,
                    peer_pin=self.pins['connect'], files=True, drop_shell='fixture', **setting)
                peer = SimpleNamespace(**vars(self.configs['connect']), peer_pin=self.pins['listen'])
                started = asyncio.get_running_loop().create_future()

                async def start(*args, **kwargs):
                    server = await real_start(*args, **kwargs)
                    started.set_result(server.sockets[0].getsockname()[1])
                    return server

                async def connect(port, message):
                    rd, wr = await asyncio.open_connection(cfg.address, port, server_hostname='clip.test',
                        ssl=clipboard.clip.tls_context(peer), ssl_shutdown_timeout=1)
                    try:
                        clipboard.clip.verify_peer(wr, peer.peer_pin)
                        wr.write(message)
                        await wr.drain()
                    except BaseException:
                        await clipboard.close(wr)
                        raise
                    return rd, wr

                with patch.object(asyncio, 'start_server', start), patch.object(clipboard, 'synchronize', sync), \
                        patch.object(reverse, 'resolve_on_host') as resolve, \
                        patch.object(reverse.wire.FileOffer, 'read') as read:
                    host = asyncio.create_task(clipboard.listener(cfg))
                    try:
                        async with asyncio.timeout(5):
                            port = await started
                            lease_rd, lease_wr = await connect(port, clipboard.DROP_SYNC)
                            try:
                                self.assertEqual(await lease_rd.readexactly(1), clipboard.FILE_READY)
                                token = await lease_rd.readexactly(clipboard.DROP_TOKEN_LEN)
                                message = reverse.PINNED_MODE + token
                                if not allowed:
                                    # Even a valid source point must not reach the resolver.
                                    message += drop.POINT.pack(*POINT)
                                rd, wr = await connect(port, message)
                                try:
                                    self.assertEqual(await rd.read(1), reverse.PINNED_READY if allowed else b'')
                                finally:
                                    await clipboard.close(wr)
                                resolve.assert_not_called()
                                read.assert_not_called()
                            finally:
                                await clipboard.close(lease_wr)
                    finally:
                        host.cancel()
                        await asyncio.gather(host, return_exceptions=True)

    async def test_final_grant_orders_real_host_lease_revocation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.mkdir()
            empty = root / 'empty.txt'
            empty.touch()
            cfg = SimpleNamespace(**vars(self.configs['listen']), address='127.0.0.1', port=0,
                peer_pin=self.pins['connect'], files=True, drop_shell='fixture')
            peer = SimpleNamespace(**vars(self.configs['connect']), peer_pin=self.pins['listen'])
            real_start = asyncio.start_server
            real_request = reverse._request
            started = asyncio.get_running_loop().create_future()
            request_seen = asyncio.Event()
            hold_request = True

            async def start(*args, **kwargs):
                server = await real_start(*args, **kwargs)
                started.set_result(server.sockets[0].getsockname()[1])
                return server

            async def sync(rd, *_):
                await rd.read()

            async def resolve(*_):
                return (empty,)

            async def request(rd):
                value = await real_request(rd)
                if value[0] == 'commit' and hold_request:
                    request_seen.set()
                    await asyncio.Future()  # Revocation cancels the host transfer.
                return value

            async def connect(port, mode):
                rd, wr = await asyncio.open_connection(cfg.address, port, server_hostname='clip.test',
                    ssl=clipboard.clip.tls_context(peer), ssl_shutdown_timeout=1)
                try:
                    clipboard.clip.verify_peer(wr, peer.peer_pin)
                    wr.write(mode)
                    await wr.drain()
                except BaseException:
                    await clipboard.close(wr)
                    raise
                return rd, wr

            with patch.object(asyncio, 'start_server', start), patch.object(clipboard, 'synchronize', sync), \
                    patch.object(reverse, 'resolve_on_host', resolve), patch.object(reverse, '_request', request):
                host = asyncio.create_task(clipboard.listener(cfg))
                try:
                    async with asyncio.timeout(15):
                        port = await started
                        for revoked_first in (True, False):
                            with self.subTest(revoked_first=revoked_first):
                                hold_request = revoked_first
                                lease_rd, lease_wr = await connect(port, clipboard.DROP_SYNC)
                                try:
                                    self.assertEqual(await lease_rd.readexactly(1), clipboard.FILE_READY)
                                    token = await lease_rd.readexactly(clipboard.DROP_TOKEN_LEN)
                                    # An old controller cannot negotiate the grantless protocol.
                                    old_rd, old_wr = await connect(port, b'R' + token)
                                    try:
                                        self.assertEqual(await old_rd.read(), b'')
                                    finally:
                                        await clipboard.close(old_wr)
                                    rd, wr = await connect(port, reverse.MODE + token)
                                    try:
                                        self.assertEqual(await rd.readexactly(1), reverse.READY)
                                        offer = await reverse.open_offer(rd, wr, POINT)

                                        async def authorize():
                                            task = asyncio.create_task(offer.authorize_commit())
                                            try:
                                                if revoked_first:
                                                    await request_seen.wait()
                                                    self.assertFalse(rd.at_eof())
                                                else:
                                                    self.assertTrue(await task)
                                                    self.assertEqual(await rd.read(), b'')
                                                await clipboard.close(lease_wr)
                                                return await task
                                            finally:
                                                task.cancel()
                                                await asyncio.gather(task, return_exceptions=True)

                                        async def read(*_):
                                            self.fail('empty files do not use range reads')

                                        receipt = reverse.receive_release(root / 'mailbox', target, offer.entries,
                                            read, lambda: not rd.at_eof(), authorize, lambda: True)
                                        if revoked_first:
                                            with self.assertRaisesRegex(ValueError, 'commit not authorized'):
                                                await receipt
                                            self.assertEqual(list(target.iterdir()), [])
                                        else:
                                            await receipt
                                            self.assertEqual(list(target.iterdir()), [target / empty.name])
                                            self.assertEqual((target / empty.name).read_bytes(), b'')
                                    finally:
                                        await clipboard.close(wr)
                                finally:
                                    await clipboard.close(lease_wr)
                                # The next session must not start until the old slot is cleared.
                                self.assertEqual(await lease_rd.read(), b'')
                finally:
                    host.cancel()
                    await asyncio.gather(host, return_exceptions=True)

    async def test_viewer_mailbox_uses_authenticated_listener_and_reads_on_demand(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            mailbox = root / 'mailbox'
            mailbox.mkdir()
            dest = root / 'destination'
            dest.mkdir()
            source = root / '中文.bin'
            empty = root / 'empty.txt'
            empty.touch()
            content = bytes(range(251)) * 2800
            source.write_bytes(content)
            fixture = root / 'fixture.py'
            fixture.write_text('import sys\n'
                'args = sys.argv[1:]\n'
                'if args[:3] in (["--source", "-1903", "69"], ["--source", "-1740", "183"]): values = args[3:5]\n'
                'elif args[:2] in (["-50", "31"], ["90", "92"]): values = args[4:5]\n'
                'else: sys.exit(1)\n'
                'for path in values: sys.stdout.buffer.write(path.encode("utf-8") + bytes([13, 10]))\n',
                encoding='ascii')
            host_config = SimpleNamespace(**vars(self.configs['listen']), address='127.0.0.1', port=0,
                peer_pin=self.pins['connect'], files=True, drop_shell='fixture', drop_pinned=True)
            started = asyncio.get_running_loop().create_future()
            real_start = asyncio.start_server
            real_spawn = asyncio.create_subprocess_exec
            real_watch = reverse.watch
            real_request = reverse._request
            real_publish = reverse._publish
            real_serve = reverse.serve
            resolve_calls, body_calls, tokens = [], [], []
            candidate_records = []
            deny_commit = False
            auxiliary_retired = asyncio.Event()
            reading = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            original_read = reverse.wire.FileOffer.read

            async def start(*args, **kwargs):
                server = await real_start(*args, **kwargs)
                started.set_result(server.sockets[0].getsockname()[1])
                return server

            async def sync(rd, *_):
                await rd.read()

            async def spawn(helper, *args, **kwargs):
                resolve_calls.append((helper, *args))
                return await real_spawn(sys._base_executable, "-S", str(fixture), *args,
                                        str(source), str(empty), str(dest), **kwargs)

            async def watch(cfg, directory, token):
                tokens.append(token)
                await real_watch(cfg, directory, token)

            async def request_frame(rd):
                value = await real_request(rd)
                if deny_commit and value[0] == 'commit':
                    self.assertTrue(any(p.suffix == '.part' for p in dest.iterdir()))
                    raise ValueError('fixture rejects commit before grant')
                return value

            async def serve(*args):
                auxiliary_retired.clear()
                try:
                    await real_serve(*args)
                finally:
                    # The listener clears the slot when this call returns.
                    loop.call_soon(auxiliary_retired.set)

            def publish_observed(path, raw, current):
                if path.name == 'reverse.candidate':
                    self.assertEqual(body_calls, [])
                    self.assertEqual(list(dest.iterdir()), [])
                    self.assertTrue(raw[reverse.CANDIDATE.size:].decode().endswith(str(dest.name)))
                    with self.assertRaises(PermissionError):
                        dest.rename(root / 'would-replace-target')
                    candidate_records.append(raw)
                return real_publish(path, raw, current)

            def record_read(offer, index, offset, count):
                body_calls.append((index, offset, count))
                if offset == reverse.wire.CHUNK and len(body_calls) > 4:
                    loop.call_soon_threadsafe(reading.set)
                    if not release.wait(5):
                        raise RuntimeError('fixture did not release source read')
                return original_read(offer, index, offset, count)

            async def rejected(cfg, token):
                rd, wr = await asyncio.open_connection(cfg.address, cfg.port,
                    ssl=clipboard.clip.tls_context(cfg), server_hostname=cfg.server_name)
                try:
                    wr.write(reverse.MODE + token)
                    await wr.drain()
                    self.assertEqual(await asyncio.wait_for(rd.read(1), 3), b'')
                finally:
                    await clipboard.close(wr)

            with patch.object(asyncio, 'start_server', start), patch.object(clipboard, 'synchronize', sync), \
                    patch.object(asyncio, 'create_subprocess_exec', spawn), \
                    patch.object(drop_session, 'physical_output_rect', return_value=(-1920, 40, 1920, 1080)), \
                    patch.object(reverse, 'watch', watch), \
                    patch.object(reverse, '_request', request_frame), patch.object(reverse, '_publish', publish_observed), \
                    patch.object(reverse, 'serve', serve), patch.object(reverse.wire.FileOffer, 'read', record_read):
                host = asyncio.create_task(clipboard.listener(host_config))
                view = None
                try:
                    cfg = SimpleNamespace(**vars(self.configs['connect']), address=host_config.address,
                        port=await asyncio.wait_for(started, 3), server_name='clip.test',
                        files=True, peer_pin=self.pins['listen'], drop_shell='controller-fixture')
                    await rejected(cfg, bytes(32))
                    view = asyncio.create_task(clipboard.connect(cfg, mailbox=mailbox))
                    async with asyncio.timeout(5):
                        while not (mailbox / 'ready').exists():
                            await asyncio.sleep(.01)
                    await rejected(cfg, bytes(32))
                    self.assertEqual(resolve_calls, [])
                    intent = mailbox / 'reverse.intent'
                    tick = ctypes.windll.kernel32.GetTickCount64
                    tick.restype = ctypes.c_uint64
                    def arm(id, age=0):
                        publish(intent, INTENT.pack(tick()-age, 0x31565244, id, *POINT))

                    arm(7)
                    name = source.name.encode('utf-8')
                    offer = await take(mailbox / 'reverse.offer')
                    self.assertEqual(offer, struct.pack('<IIQI', 7, 2, len(content), len(name)) + name
                                     + struct.pack('<QI', 0, len(empty.name)) + empty.name.encode())
                    self.assertEqual(resolve_calls, [('fixture', '--source', '-1903', '69')])
                    request, result = mailbox / 'reverse.drop', mailbox / 'reverse.result'
                    publish(request, RELEASE.pack(6, -50, 31))  # Stale release: no resolver or body.
                    await asyncio.sleep(.15)
                    self.assertEqual(body_calls, [])
                    self.assertEqual(len(resolve_calls), 1)
                    self.assertFalse(result.exists())
                    publish(request, RELEASE.pack(7, 123, 31))  # Non-Shell point.
                    self.assertEqual(await take(result), struct.pack('<II', 7, 0))
                    self.assertEqual(body_calls, [])

                    arm(8)
                    await take(mailbox / 'reverse.offer')
                    publish(request, RELEASE.pack(8, -50, 31))
                    self.assertEqual(await take(result), struct.pack('<II', 8, 1))
                    self.assertEqual(set(p.name for p in dest.iterdir()), {source.name, empty.name})
                    self.assertEqual((dest / source.name).read_bytes(), content)
                    self.assertEqual((dest / empty.name).read_bytes(), b'')
                    self.assertEqual(len(body_calls), 3)
                    (dest / source.name).unlink()
                    (dest / empty.name).unlink()

                    arm(9)
                    await take(mailbox / 'reverse.offer')
                    publish(request, RELEASE.pack(9, -50, 31))
                    await asyncio.wait_for(reading.wait(), 4)
                    arm(10, 3000)
                    self.assertEqual(await take(mailbox / 'reverse.offer'), struct.pack('<II', 10, 0))
                    release.set()
                    self.assertFalse(result.exists())
                    self.assertEqual(list(dest.iterdir()), [])
                    self.assertEqual(set(p.name for p in mailbox.iterdir()), {'ready', 'reverse.intent', 'reverse.drop'})
                    request.unlink()
                    intent.unlink()
                    self.assertEqual(source.read_bytes(), content)
                    view.cancel()
                    await asyncio.gather(view, return_exceptions=True)
                    self.assertFalse((mailbox / 'ready').exists())
                    # A controller with a new lease cannot reuse the previous token.
                    view = asyncio.create_task(clipboard.connect(cfg, mailbox=mailbox))
                    async with asyncio.timeout(5):
                        while len(tokens) != 2:
                            if view.done():
                                await view
                            await asyncio.sleep(.01)
                    await rejected(cfg, tokens[0])
                    # Optional native producer supplied by the private-station harness.
                    if event := os.environ.get('RTC_REVERSE_EVENT_TEST'):
                        async with asyncio.timeout(4):
                            while not (mailbox / 'ready').exists():
                                await asyncio.sleep(.01)
                        with socket.socket() as sink:
                            sink.bind(('127.0.0.1', 0))
                            sink.listen()
                            proc = await real_spawn(event, str(sink.getsockname()[1]), str(mailbox), 'bridge',
                                env=dict(os.environ, RTC_DROP_MAILBOX=str(mailbox), RTC_REVERSE_DRAG_EXPERIMENTAL='1'),
                                stdout=asyncio.subprocess.PIPE)
                            try:
                                out, _ = await asyncio.wait_for(proc.communicate(), 10)
                                self.assertEqual(proc.returncode, 0, out)
                                self.assertIn(b'reverse file drag: copied', out)
                                sink.settimeout(2)
                                with sink.accept()[0] as peer:
                                    peer.settimeout(2)
                                    self.assertEqual(peer.makefile('rb').read(), b'')
                            finally:
                                if proc.returncode is None:
                                    proc.kill()
                                    await proc.wait()
                        self.assertEqual(set(p.name for p in dest.iterdir()), {source.name, empty.name})
                        self.assertEqual((dest / source.name).read_bytes(), content)
                        self.assertEqual((dest / empty.name).read_bytes(), b'')
                        self.assertEqual(resolve_calls[-2:], [('fixture', '--source', '-1740', '183'),
                                                              ('controller-fixture', '-50', '31')])
                        for scenario in ('pinned-hidden', 'pinned-occluded', 'pinned-unpainted', 'pinned-stale',
                                         'pinned-timeout', 'pinned-denied', 'pinned', 'pinned-inside'):
                            await asyncio.wait_for(auxiliary_retired.wait(), 3)
                            deny_commit = scenario == 'pinned-denied'
                            for p in dest.iterdir():
                                p.unlink()
                            body_calls.clear()
                            with socket.socket() as sink:
                                sink.bind(('127.0.0.1', 0))
                                sink.listen()
                                proc = await real_spawn(event, str(sink.getsockname()[1]), str(mailbox), scenario,
                                    env=dict(os.environ, RTC_DROP_MAILBOX=str(mailbox),
                                             RTC_REVERSE_DRAG_EXPERIMENTAL='0', RTC_REVERSE_DRAG_PINNED='1'),
                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                                try:
                                    out, _ = await asyncio.wait_for(proc.communicate(), 10)
                                    self.assertEqual(proc.returncode, 0, (scenario, out, resolve_calls[-4:]))
                                    self.assertEqual(b'reverse file drag: copied' in out, scenario == 'pinned', (scenario, out))
                                    sink.settimeout(2)
                                    with sink.accept()[0] as peer:
                                        peer.settimeout(2)
                                        expected = (b'p 937 1328\nb 0 d\np 1171 1406\nb 0 u\n'
                                                    if scenario == 'pinned-inside' else b'')
                                        self.assertEqual(peer.makefile('rb').read().splitlines(), expected.splitlines())
                                finally:
                                    if proc.returncode is None:
                                        proc.kill()
                                        await proc.wait()
                            if scenario == 'pinned':
                                self.assertEqual((dest / source.name).read_bytes(), content)
                                self.assertEqual((dest / empty.name).read_bytes(), b'')
                            else:
                                if deny_commit:
                                    self.assertIn(b'reverse file drag: rejected', out)
                                    self.assertEqual(len(body_calls), 3)
                                else:
                                    self.assertEqual(body_calls, [])
                                self.assertEqual(list(dest.iterdir()), [])
                            if scenario != 'pinned-inside':
                                self.assertEqual(resolve_calls[-2:], [('fixture', '--source', '-1740', '183'),
                                                                      ('controller-fixture', '90', '92')])
                            async with asyncio.timeout(3):
                                while set(mailbox.iterdir()) != {mailbox / 'ready'}:
                                    await asyncio.sleep(.02)
                                # The marker can disappear before the bridge closes its pin.
                                while True:
                                    try:
                                        dest.rename(root / 'retired-pin').rename(dest)
                                        break
                                    except PermissionError:
                                        await asyncio.sleep(.02)
                            print('PASS native reverse', scenario, flush=True)
                        nonces = [reverse.CANDIDATE.unpack_from(raw)[2] for raw in candidate_records]
                        self.assertEqual(len(nonces), 7)
                        self.assertEqual(len(set(nonces)), len(nonces))
                finally:
                    release.set()
                    if view:
                        view.cancel()
                    host.cancel()
                    await asyncio.gather(*(t for t in (view, host) if t), return_exceptions=True)
