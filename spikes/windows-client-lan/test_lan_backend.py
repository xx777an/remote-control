import asyncio
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENTRY = Path(__file__).with_name('lan_backend.py')


@unittest.skipUnless(shutil.which('openssl'), 'OpenSSL CLI required')
class Lan(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)

        def openssl(*args):
            return subprocess.check_output(['openssl', *args], cwd=cls.root, stderr=subprocess.PIPE)

        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=Fixture CA',
                '-keyout', 'ca.key', '-out', 'ca.pem', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        cls.identities = {}
        ext = cls.root / 'leaf.ext'
        ext.write_text(chr(10).join(['basicConstraints=critical,CA:FALSE',
                                      'keyUsage=critical,digitalSignature,keyEncipherment',
                                      'extendedKeyUsage=serverAuth,clientAuth', 'subjectAltName=DNS:fixture.test', '']))
        for code in ('310000001', '310000002', '333333333'):
            openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=fixture.test',
                    '-keyout', code + '.key', '-out', code + '.csr')
            openssl('x509', '-req', '-in', code + '.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key',
                    '-CAcreateserial', '-days', '1', '-out', code + '.pem', '-extfile', ext.name)
            pin = hashlib.sha256(openssl('x509', '-in', code + '.pem', '-outform', 'DER')).hexdigest()
            cls.identities[code] = dict(ca='ca.pem', cert=code + '.pem', key=code + '.key', pin=pin)

    async def asyncSetUp(self):
        self.hits = asyncio.Queue()
        self.channels = {}
        for name in ('http', 'input', 'cursor'):
            async def echo(reader, writer, name=name):
                self.hits.put_nowait(('open', name))
                try:
                    while data := await reader.read(65536):
                        writer.write(name.encode() + b':' + data)
                        await writer.drain()
                finally:
                    writer.close()
                    await writer.wait_closed()
                    self.hits.put_nowait(('close', name))
            server = await asyncio.start_server(echo, '127.0.0.1', 0)
            self.addAsyncCleanup(self.close_server, server)
            self.channels[name] = server.sockets[0].getsockname()[1]

    @staticmethod
    async def close_server(server):
        server.close()
        await server.wait_closed()

    def config(self, code, port, peer, peer_port, *, peer_pin=None):
        identity = self.identities[code]
        return dict(device_code=code, listen=dict(address='127.0.0.1', port=port),
                    tls={k: identity[k] for k in ('ca', 'cert', 'key')}, channels=self.channels,
                    peers={peer: dict(address='127.0.0.1', port=peer_port, server_name='fixture.test',
                                      pin=peer_pin or self.identities[peer]['pin'])})

    async def launch(self, config):
        file = self.root / (config['device_code'] + '.json')
        file.write_text(json.dumps(config), encoding='ascii')
        p = await asyncio.create_subprocess_exec(str(getattr(self, 'python', sys.executable)), '-B', str(getattr(self, 'entry', ENTRY)), str(file),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.root,
                    env=getattr(self, 'environment', None))
        self.addAsyncCleanup(self.stop, p)
        await self.expect(p, 'READY')
        return p

    @staticmethod
    async def send(p, line):
        p.stdin.write(line.encode('ascii') + bytes([10]))
        await p.stdin.drain()

    async def expect(self, p, line):
        data = await asyncio.wait_for(p.stdout.readline(), 5)
        if not data:
            self.fail('backend exited: ' + (await p.stderr.read()).decode(errors='replace'))
        got = data.decode('ascii').strip()
        if line.endswith(' '):
            self.assertTrue(got.startswith(line), got)
        else:
            self.assertEqual(got, line)
        return got.split()[1:]

    async def stop(self, p):
        if p.returncode is None:
            try:
                await self.send(p, 'QUIT')
                await asyncio.wait_for(p.communicate(), 5)
            except (TimeoutError, OSError):
                if p.returncode is None:
                    p.kill()
                await p.communicate()
                raise
        self.assertEqual(p.returncode, 0)

    async def pair(self, *, pin=None):
        # Launch the host on an ephemeral port reserved by the OS; discover it
        # via a temporary reservation since the public READY contract has no port.
        import socket
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        a, b = '310000001', '310000002'
        host = await self.launch(self.config(b, port, a, port))
        controller = await self.launch(self.config(a, 0, b, port, peer_pin=pin))
        return host, controller, port

    async def enable(self, host):
        await self.send(host, 'PASSWORD 012345')
        await self.send(host, 'ACCEPT')  # IPC fence; PASSWORD is silent.
        await self.expect(host, 'ERROR NO_REQUEST')

    async def denied(self, controller):
        await self.expect(controller, 'ERROR NOT_ADMITTED')
        await self.expect(controller, 'CLOSED')
        self.assertTrue(self.hits.empty())

    async def test_inbound_default_off_and_password_attempts_are_limited(self):
        host, controller, _ = await self.pair()
        await self.send(controller, 'CONNECT 310000002 012345')
        await self.denied(controller)
        await self.enable(host)
        for password in ['000000'] * 5 + ['012345']:
            await self.send(controller, f'CONNECT 310000002 {password}')
            await self.denied(controller)

    async def test_approval_rejection_disconnect_and_acceptance(self):
        host, controller, _ = await self.pair()
        await self.enable(host)
        for outcome in ('REJECT', 'END', 'ACCEPT'):
            await self.send(controller, 'CONNECT 310000002 -')
            await self.expect(host, 'REQUEST 310000001')
            self.assertTrue(self.hits.empty())
            if outcome == 'END':
                await self.send(controller, 'END')
                await self.expect(controller, 'CLOSED')
                await self.expect(host, 'CLOSED')
                await self.send(host, 'ACCEPT')
                await self.expect(host, 'ERROR NO_REQUEST')
            else:
                await self.send(host, outcome)
                if outcome == 'REJECT':
                    await self.denied(controller)
                    await self.expect(host, 'CLOSED')
                else:
                    await self.expect(host, 'HOST')
                    await self.expect(controller, 'VIEW ')
                    await self.send(controller, 'END')
                    await self.expect(controller, 'CLOSED')
                    await self.expect(host, 'CLOSED')

    async def test_wrong_host_pin(self):
        host, controller, _ = await self.pair(pin='0' * 64)
        await self.enable(host)
        await self.send(controller, 'CONNECT 310000002 012345')
        await self.denied(controller)

    async def test_attachment_requires_current_token_and_owning_pin(self):
        import socket
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        cfg = self.config('310000002', port, '310000001', port)
        cfg['peers']['310000003'] = dict(cfg['peers']['310000001'], pin=self.identities['333333333']['pin'])
        host = await self.launch(cfg)
        await self.enable(host)

        async def request(identity, wire):
            ctx = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
            ctx.load_cert_chain(str(self.root / (identity + '.pem')), str(self.root / (identity + '.key')))
            rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx, server_hostname='fixture.test')
            self.addAsyncCleanup(self.close_stream, wr)
            wr.write(wire)
            await wr.drain()
            return rd

        first = await request('310000001', b'RCL1O310000002P012345')
        old = await asyncio.wait_for(first.readexactly(37), 2)
        self.assertEqual(old[:5], b'RCL1G')
        await self.expect(host, 'HOST')
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(first.read(1), 2), b'')
        second = await request('310000001', b'RCL1O310000002P012345')
        current = await asyncio.wait_for(second.readexactly(37), 2)
        self.assertNotEqual(old[5:], current[5:])
        await self.expect(host, 'HOST')
        for identity, token in [('310000001', old[5:]), ('333333333', current[5:])]:
            denied = await request(identity, b'RCL1A' + token + bytes([1]))
            self.assertEqual(await asyncio.wait_for(denied.read(1), 2), b'')
            self.assertTrue(self.hits.empty())
        accepted = await request('310000001', b'RCL1A' + current[5:] + bytes([1]))
        self.assertEqual(await asyncio.wait_for(accepted.readexactly(5), 2), b'RCL1T')
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 2), ('open', 'input'))
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(accepted.read(1), 2), b'')
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 2), ('close', 'input'))

    async def test_plaintext_unpaired_and_attachment_without_lease_are_denied(self):
        host, _, port = await self.pair()
        await self.enable(host)
        for code, request in ((None, b'RCL1O310000002P012345'),
                              ('333333333', b'RCL1O310000002P012345'),
                              ('310000001', b'RCL1A' + bytes(33))):
            ctx = None
            if code:
                ctx = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
                ctx.load_cert_chain(str(self.root / (code + '.pem')), str(self.root / (code + '.key')))
            rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx,
                                                    server_hostname='fixture.test' if ctx else None)
            try:
                wr.write(request)
                await wr.drain()
                self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
            except ConnectionResetError:
                pass
            finally:
                wr.close()
                try:
                    await wr.wait_closed()
                except ConnectionResetError:
                    pass
            self.assertTrue(self.hits.empty())

    async def test_clipboard_handshake_is_bound_to_the_active_grant(self):
        import socket
        self.environment = dict(os.environ, PYTHONPATH=str(ENTRY.parents[2] / 'tools'))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        a, b = '310000001', '310000002'
        config = self.config(b, port, a, port)
        config['clipboard'] = True
        host = await self.launch(config)
        await self.enable(host)
        ctx = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
        ctx.load_cert_chain(str(self.root / (a + '.pem')), str(self.root / (a + '.key')))

        async def request(payload):
            rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx, server_hostname='fixture.test')
            self.addAsyncCleanup(self.close_stream, wr)
            wr.write(payload)
            await wr.drain()
            return rd

        def attach(token):
            return b'RCL1A' + token + bytes([3])

        before = await request(attach(bytes(32)))
        self.assertEqual(await asyncio.wait_for(before.read(1), 2), b'')
        control = await request(b'RCL1O' + b.encode() + b'P012345')
        grant = await asyncio.wait_for(control.readexactly(37), 2)
        self.assertEqual(grant[:5], b'RCL1G')
        await self.expect(host, 'HOST')
        denied = await request(attach(bytes(32)))
        self.assertEqual(await asyncio.wait_for(denied.read(1), 2), b'')
        clipboard = await request(attach(grant[5:]))
        marker = b'RCL1TRTC-CLIP-DATA/3'
        # Do not answer FILE_HELLO: this test must not open the real clipboard.
        self.assertEqual(await asyncio.wait_for(clipboard.readexactly(len(marker)), 2), marker)
        duplicate = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(duplicate.read(1), 2), b'')
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(clipboard.read(1), 2), b'')
        revoked = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(revoked.read(1), 2), b'')

    async def test_audio_attachment_requires_current_grant_and_ends_with_session(self):
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        a, b = '310000001', '310000002'
        config = self.config(b, port, a, port)
        config['audio'] = True
        bundle = self.root / 'audio-test-bundle'
        features = bundle / 'features'
        features.mkdir(parents=True)
        self.entry = bundle / ENTRY.name
        shutil.copy2(ENTRY, self.entry)
        for asset in ('rtc_audio_capture.exe', 'ffmpeg.exe', 'ffplay.exe', 'rtc_audio_volume.exe'):
            (features / asset).touch()
        # In place of WASAPI, send a distinct byte and verify the real TLS backend owns its lifetime.
        (features / 'rtc_audio.py').write_text('import asyncio' + chr(10) + chr(10).join((
            '', 'async def host(config, writer, valid):', '    assert valid()',
            "    writer.write(b'S')", '    await writer.drain()', '    await asyncio.Future()',
            'async def until_disconnect(reader, stream):', '    await stream',
            'async def play_stream(config, reader, status, control):',
            '    control.write_bytes(await reader.readexactly(1))', '    await reader.read()', '')), encoding='ascii')
        host = await self.launch(config)
        await self.enable(host)
        ctx = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
        ctx.load_cert_chain(str(self.root / (a + '.pem')), str(self.root / (a + '.key')))

        async def request(payload):
            rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx, server_hostname='fixture.test')
            self.addAsyncCleanup(self.close_stream, wr)
            wr.write(payload)
            await wr.drain()
            return rd

        def attach(token):
            return b'RCL1A' + token + bytes([4])

        before = await request(attach(bytes(32)))
        self.assertEqual(await asyncio.wait_for(before.read(1), 2), b'')
        control = await request(b'RCL1O' + b.encode() + b'P012345')
        grant = await asyncio.wait_for(control.readexactly(37), 2)
        await self.expect(host, 'HOST')
        denied = await request(attach(bytes(32)))
        self.assertEqual(await asyncio.wait_for(denied.read(1), 2), b'')
        audio = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(audio.readexactly(6), 2), b'RCL1TS')
        duplicate = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(duplicate.read(1), 2), b'')
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(audio.read(1), 2), b'')
        revoked = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(revoked.read(1), 2), b'')

        # Both production backend processes negotiate the same attachment.
        played = bundle / 'played'
        self.environment = dict(os.environ, RTC_LAN_AUDIO_CONTROLS=str(played))
        cfg = self.config(a, 0, b, port)
        cfg['audio'] = True
        controller = await self.launch(cfg)
        await self.send(controller, 'CONNECT 310000002 -')
        await self.expect(host, 'REQUEST 310000001')
        self.assertFalse(played.exists())
        await self.send(host, 'ACCEPT')
        await self.expect(host, 'HOST')
        await self.expect(controller, 'VIEW ')
        async with asyncio.timeout(3):
            while not played.exists():
                await asyncio.sleep(.02)
        self.assertEqual(played.read_bytes(), b'S')
        await self.send(controller, 'END')
        await self.expect(controller, 'CLOSED')
        await self.expect(host, 'CLOSED')

    async def test_forward_drop_uses_authorized_lease_and_copies_without_overwrite(self):
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        a, b = '310000001', '310000002'
        config = self.config(b, port, a, port)
        config['drop'] = True
        tools = ENTRY.parents[2] / 'tools'
        bundle = self.root / 'drop-test-bundle'
        features = bundle / 'features'
        features.mkdir(parents=True)
        for module in ('rtc_drop_session.py', 'rtc_drop.py', 'rtc_drop_reverse.py',
                       'clipboard_filewire.py', 'clipboard_text.py'):
            shutil.copy2(tools / module, features / module)
        (features / 'resolve.exe').touch()
        destination = bundle / 'destination'
        destination.mkdir()
        shutil.copy2(ENTRY, bundle / ENTRY.name)
        runner = bundle / 'runner.py'
        runner.write_text(chr(10).join((
            'import sys', 'from pathlib import Path',
            'sys.path.insert(0, str(Path(__file__).parent / "features"))',
            'import lan_backend, rtc_drop_session',
            'async def resolve(helper, point):',
            '    assert point == (0, 640, 480, 320, 240)',
            '    return Path(__file__).parent / "destination"',
            'rtc_drop_session.resolve_on_host = resolve',
            'original = rtc_drop_session.host_resume',
            'async def trace(*args):',
            '    try: await original(*args)',
            '    except Exception as exc:',
            '        Path(__file__).with_name("trace").write_text(repr(exc))',
            '        raise',
            'rtc_drop_session.host_resume = trace', 'lan_backend.main()', '')), encoding='ascii')
        self.entry = runner
        host = await self.launch(config)
        await self.enable(host)
        ctx = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
        ctx.load_cert_chain(str(self.root / (a + '.pem')), str(self.root / (a + '.key')))

        async def request(payload):
            rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx, server_hostname='fixture.test')
            self.addAsyncCleanup(self.close_stream, wr)
            wr.write(payload)
            await wr.drain()
            return rd, wr

        def attach(token):
            return b'RCL1A' + token + bytes([5])

        denied, _ = await request(attach(bytes(32)))
        self.assertEqual(await asyncio.wait_for(denied.read(1), 2), b'')
        control, _ = await request(b'RCL1O' + b.encode() + b'P012345')
        grant = await asyncio.wait_for(control.readexactly(37), 2)
        await self.expect(host, 'HOST')
        sys.path.insert(0, str(tools))
        try:
            import rtc_drop_session as drop
        finally:
            sys.path.remove(str(tools))
        origin = bundle / 'sample.bin'
        sample = bytes(range(256)) * 281
        origin.write_bytes(sample)
        for expected in (True, False):
            rd, wr = await request(attach(grant[5:]))
            self.assertEqual(await asyncio.wait_for(rd.readexactly(5), 2), b'RCL1T')
            from contextlib import closing
            with closing(drop.wire.FileOffer([origin])) as offer:
                sender = drop.ResumeSender(offer, (0, 640, 480, 320, 240))
                try:
                    self.assertEqual(await sender.transfer(rd, wr, retry=False), expected)
                except asyncio.IncompleteReadError:
                    trace = bundle / 'trace'
                    self.fail(f'drop EOF: copied={list(destination.iterdir())}; exception={trace.read_text() if trace.exists() else None}')
            self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
            self.assertEqual((destination / origin.name).read_bytes(), sample)
        self.assertEqual(origin.read_bytes(), sample)
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        gone, _ = await request(attach(grant[5:]))
        self.assertEqual(await asyncio.wait_for(gone.read(1), 2), b'')

        # Exercise VIEW -> per-view mailbox -> actual outgoing attachment and sender.
        import ctypes
        mailbox = bundle / 'mailbox'
        mailbox.mkdir()
        self.environment = dict(os.environ, RTC_LAN_DROP_MAILBOX=str(mailbox))
        cfg = self.config(a, 0, b, port)
        cfg['drop'] = True
        controller = await self.launch(cfg)
        self.assertFalse((mailbox / 'ready').exists())
        await self.send(controller, 'CONNECT 310000002 012345')
        await self.expect(host, 'HOST')
        await self.expect(controller, 'VIEW ')
        async with asyncio.timeout(3):
            while not (mailbox / 'ready').exists():
                await asyncio.sleep(.02)
        another = origin.with_name('mailbox-source.bin')
        another.write_bytes(sample[::-1])
        name = str(another).encode('utf-16le')
        tick = ctypes.windll.kernel32.GetTickCount64
        tick.restype = ctypes.c_uint64
        record = drop.drop.HEADER.pack(tick(), 0x31504452, 0, 640, 480, 320, 240, 1)
        stage = mailbox / 'stage-fixture'
        stage.write_bytes(record + drop.drop.U32.pack(len(name) // 2) + name)
        stage.rename(mailbox / 'pending')
        published = destination / another.name
        async with asyncio.timeout(4):
            while not published.exists():
                await asyncio.sleep(.02)
        await self.send(controller, 'END')
        await self.expect(controller, 'CLOSED')
        await self.expect(host, 'CLOSED')
        self.assertEqual(published.read_bytes(), another.read_bytes())
        self.assertEqual(list(mailbox.iterdir()), [])

    async def test_one_lease_revokes_all_live_attachments_and_partial_drop(self):
        import socket
        from types import SimpleNamespace
        from unittest.mock import patch
        import lan_backend as lan
        tools = str(ENTRY.parents[2] / 'tools')
        sys.path.insert(0, tools)
        self.addCleanup(sys.path.remove, tools)
        import rtc_audio
        import rtc_drop_session as drop

        with socket.socket() as reserved:
            reserved.bind(('127.0.0.1', 0))
            port = reserved.getsockname()[1]
        a, b = '310000001', '310000002'
        path = self.root / 'all-attachments.json'
        path.write_text(json.dumps(self.config(b, port, a, port)), encoding='ascii')
        cfg = lan.load_config(path)
        events, stopped = asyncio.Queue(), set()
        async def fixture_stream(label, writer):
            try:
                await lan.send(writer, label.encode('ascii'))
                await asyncio.Future()
            finally:
                stopped.add(label)

        async def clipboard(_, wr, **kwargs):
            await fixture_stream('clip', wr)

        async def audio(_, wr, valid):
            self.assertTrue(valid())
            await fixture_stream('audio', wr)

        cfg.clipboard = clipboard
        cfg.audio = SimpleNamespace(module=SimpleNamespace(until_disconnect=rtc_audio.until_disconnect, host=audio))
        cfg.drop = SimpleNamespace(module=drop, helper=None)
        backend = lan.Backend(cfg)
        backend.command(['PASSWORD', '012345'])
        backend.event = lambda *tokens: events.put_nowait(tokens)
        listener = await asyncio.start_server(backend.incoming, *cfg.listen, ssl=cfg.contexts[1])
        self.addAsyncCleanup(self.close_server, listener)
        client = ssl.create_default_context(cafile=str(self.root / 'ca.pem'))
        client.load_cert_chain(str(self.root / (a + '.pem')), str(self.root / (a + '.key')))

        async def connect(payload):
            rd, wr = await asyncio.open_connection(*cfg.listen, ssl=client, server_hostname='fixture.test')
            self.addAsyncCleanup(self.close_stream, wr)
            await lan.send(wr, payload)
            return rd, wr

        async def test_session(revoke, target):
            async with asyncio.timeout(8):
                control, control_writer = await connect(lan.OPEN + b.encode('ascii') + b'P012345')
                await lan.expect(control, lan.GRANT)
                token = await control.readexactly(32)
                self.assertEqual(await events.get(), ('HOST',))
                readers = []
                for index in range(6):
                    rd, wr = await connect(lan.ATTACH + token + bytes([index]))
                    await lan.expect(rd, lan.ATTACHED)
                    readers.append(rd)
                await lan.expect(readers[lan.CLIPBOARD], b'clip')
                await lan.expect(readers[lan.AUDIO], b'audio')
                generation, size = 7, drop.wire.CHUNK
                await drop.send(wr, ('drop', generation, (0, 640, 480, 320, 240), [('sample.bin', size * 2)]))
                self.assertEqual(await drop.read_request(rd), ('read', generation, 0, 0, size))
                await drop.send(wr, ('data', generation, 0, 0, bytes(size)))
                self.assertEqual(await drop.read_request(rd), ('read', generation, 0, size, size))
                self.assertEqual(len(list(target.glob('.rtc-drop-*.part'))), 1)
                lease = backend.lease
                self.assertCountEqual(list(lease.children.values()), list(range(6)))
                if revoke:
                    backend.command(['END'])
                else:
                    lan.abort(control_writer)
                self.assertEqual(await events.get(), ('CLOSED',))
                self.assertIsNone(backend.lease)
                self.assertFalse(lease.children)
                self.assertEqual(stopped, {'clip', 'audio'})
                self.assertEqual(list(target.iterdir()), [])
                self.assertEqual(await asyncio.gather(*(r.read(1) for r in readers)), [b''] * 6)
                for index in (lan.CLIPBOARD, lan.AUDIO, lan.DROP):
                    denied, _ = await connect(lan.ATTACH + token + bytes([index]))
                    self.assertEqual(await denied.read(1), b'')

        for revoke in (True, False):
            stopped.clear()
            target = self.root / ('all-target-revoke' if revoke else 'all-target-lost')
            target.mkdir()
            async def resolve(_, point):
                self.assertEqual(point, (0, 640, 480, 320, 240))
                return target
            with patch.object(drop, 'resolve_on_host', resolve):
                await test_session(revoke, target)

    async def test_password_routes_only_after_grant_and_end_closes_all(self):
        host, controller, _ = await self.pair()
        await self.enable(host)
        await self.send(controller, 'CONNECT 310000002 012345')
        ports = await self.expect(controller, 'VIEW ')
        self.assertEqual(len(ports), 3)
        await self.expect(host, 'HOST')
        self.assertTrue(self.hits.empty())
        streams = []
        for name, port in zip(self.channels, ports):
            rd, wr = await asyncio.open_connection('127.0.0.1', int(port))
            self.addAsyncCleanup(self.close_stream, wr)
            streams.append(rd)
            wr.write(b'synthetic')
            await wr.drain()
            expected = name.encode() + b':synthetic'
            self.assertEqual(await asyncio.wait_for(rd.readexactly(len(expected)), 2), expected)
            self.assertEqual(await asyncio.wait_for(self.hits.get(), 2), ('open', name))
        await self.send(host, 'END')
        await self.expect(host, 'CLOSED')
        await self.expect(controller, 'CLOSED')
        for rd in streams:
            self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
        self.assertEqual({await asyncio.wait_for(self.hits.get(), 2) for _ in streams},
                         {('close', name) for name in self.channels})
        for port in ports:
            with self.assertRaises(OSError):
                await asyncio.open_connection('127.0.0.1', int(port))

    async def test_both_backends_exchange_clipboard_payloads_and_stop_with_view(self):
        self.environment = dict(os.environ, PYTHONPATH=os.pathsep.join((str(ENTRY.parent), str(ENTRY.parents[2] / 'tools'))))
        self.entry = self.root / 'clipboard_fixture.py'
        self.entry.write_text('''import ctypes
from concurrent.futures import Future
from pathlib import Path
import sys
import clipboard_file_session as clip
import lan_backend

code = Path(sys.argv[1]).stem
phase_file = Path('phase')

class FixtureClipboard:
    def __init__(self, images, read):
        assert images
        self.phase = ''
        self.read = read
        self.ready = Future()
        self.ready.set_result(None)

    async def call(self, kind, *args):
        if kind == 'poll':
            phase = phase_file.read_text() if phase_file.exists() else 'text'
            seq = ctypes.windll.user32.GetClipboardSequenceNumber()
            if phase == self.phase or phase not in ('text', 'image', 'file'):
                return False, seq, None
            self.phase = phase
            if phase == 'image':
                payload = clip.clip.DIB.pack(40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0) + bytes([int(code[-1]), 20, 30, 0])
            elif phase == 'file':
                source = Path(code + '.sample').resolve()
                source.write_bytes(('file-' + code).encode())
                payload = clip.clip.FileSelection((source,))
            else:
                payload = 'synthetic-' + code
            return True, seq, payload
        if kind == 'apply':
            value = args[0]
            if isinstance(value, bytes):
                Path(code + '.image').write_bytes(value)
            else:
                Path(code + '.received').write_text(value, encoding='ascii')
        if kind == 'offer' and args[1]:
            generation, ((_, size),) = args
            data = await self.read(generation, 0, 0, size)
            Path(code + '.file').write_bytes(data)
        return True

    async def close(self):
        Path(code + '.closed').touch()

clip.ClipboardSTA = FixtureClipboard
sys.exit(lan_backend.main())
''', encoding='ascii')
        base_config = self.config
        self.config = lambda *args, **kwargs: dict(base_config(*args, **kwargs), clipboard=True)
        host, controller, _ = await self.pair()
        await self.enable(host)
        await self.send(controller, 'CONNECT 310000002 -')
        await self.expect(host, 'REQUEST 310000001')
        self.assertEqual(list(self.root.glob('*.received')), [])
        await self.send(host, 'ACCEPT')
        await self.expect(host, 'HOST')
        self.assertEqual(len(await self.expect(controller, 'VIEW ')), 3)
        codes = ('310000001', '310000002')

        async def read_both(suffix):
            received = [self.root / (code + suffix) for code in codes]
            async with asyncio.timeout(4):
                while not all(p.is_file() and p.stat().st_size for p in received):
                    await asyncio.sleep(.02)
            return [p.read_bytes() for p in received]

        self.assertEqual(await read_both('.received'), [('synthetic-' + code).encode() for code in reversed(codes)])
        phase = self.root / 'phase'
        phase.write_text('image')
        self.assertEqual([data[-4:] for data in await read_both('.image')],
                         [bytes([int(code[-1]), 20, 30, 0]) for code in reversed(codes)])
        phase.write_text('file')
        self.assertEqual(await read_both('.file'), [('file-' + code).encode() for code in reversed(codes)])
        await self.send(controller, 'END')
        await self.expect(controller, 'CLOSED')
        await self.expect(host, 'CLOSED')
        self.assertTrue(all((self.root / (code + '.closed')).is_file() for code in codes))

    @staticmethod
    async def close_stream(wr):
        wr.close()
        await wr.wait_closed()
