"""Real sidecar processes and loopback discovery/TLS with an echo engine."""
import asyncio
import base64
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from lan_auto_identity import configure
import lan_discovery

LOOPBACK = '127.0.0.1'


def run_with_local_discovery():
    # Keep the real UDP protocol, but allocate a separate ephemeral discovery
    # port per profile so both processes can run on this one Windows machine.
    import lan_backend
    import lan_discovery

    registry = Path(os.environ['LAN_AUTH_FIXTURE'])

    async def start(*, code, address, port):
        transport = await lan_discovery.start(code=code, address=address, port=port, discovery_port=0)
        record = registry / code
        record.write_text(str(transport.get_extra_info('sockname')[1]), encoding='ascii')

        def close():
            transport.close()
            record.unlink()

        return SimpleNamespace(close=close)

    async def resolve(code, *, listen_address, timeout):
        try:
            port = int((registry / code).read_text(encoding='ascii'))
        except FileNotFoundError:
            return None
        return await lan_discovery.resolve(code, listen_address=listen_address, timeout=timeout,
                                           target=(LOOPBACK, port))

    sys.modules['lan_discovery'] = SimpleNamespace(start=start, resolve=resolve)
    return lan_backend.main()


class AutomaticTls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='auto-auth-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hits = asyncio.Queue()
        server = await asyncio.start_server(self.echo, LOOPBACK, 0)
        self.addAsyncCleanup(self.close_server, server)
        self.port = server.sockets[0].getsockname()[1]

    async def echo(self, reader, writer):
        self.hits.put_nowait('open')
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            self.hits.put_nowait('closed')

    async def config(self, name):
        profile = self.root / name
        profile.mkdir()
        code, settings = await asyncio.to_thread(configure, profile, LOOPBACK)
        # Leave generated identity files alone; supplement settings with echo
        # ports rather than starting capture, input, or auxiliary features.
        cfg = json.loads(settings.read_text(encoding='ascii'))
        cfg.update(channels=dict.fromkeys(('http', 'input', 'cursor'), self.port),
                   clipboard=False, audio=False, drop=False)
        path = settings.with_name('fixture.json')
        path.write_text(json.dumps(cfg), encoding='ascii')
        return code, path

    async def launch(self, path, expected='READY', *, name=None):
        env = dict(os.environ, LAN_AUTH_FIXTURE=str(self.root))
        env.pop('RTC_LAN_DEVICE_NAME', None)
        if name is not None:
            env['RTC_LAN_DEVICE_NAME'] = name
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-B', '-c',
            'from test_lan_auto_auth import run_with_local_discovery; raise SystemExit(run_with_local_discovery())',
            str(path), cwd=Path(__file__).resolve().parent,
            env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        ready = False

        async def cleanup():
            await self.stop(proc, ready)

        self.addAsyncCleanup(cleanup)
        await self.line(proc, expected)
        ready = expected in ('READY', 'READY ')
        return proc

    async def stop(self, proc, ready):
        if proc.returncode is None:
            try:
                if ready:
                    await self.send(proc, 'QUIT')
                _, stderr = await asyncio.wait_for(proc.communicate(), 8)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.communicate()
        else:
            _, stderr = await proc.communicate()
        if ready:
            self.assertEqual(proc.returncode, 0, stderr.decode(errors='replace'))
            self.assertEqual(stderr, b'')

    @staticmethod
    async def send(proc, line):
        proc.stdin.write(line.encode('ascii') + bytes([10]))
        await proc.stdin.drain()

    async def line(self, proc, expected):
        got = (await asyncio.wait_for(proc.stdout.readline(), 5)).decode('ascii').strip()
        if expected.endswith(' '):
            self.assertTrue(got.startswith(expected), got)
        else:
            self.assertEqual(got, expected)
        return got.split()[1:]

    async def enable(self, host):
        await self.send(host, 'PASSWORD 012345')
        await self.send(host, 'ACCEPT')  # IPC fence
        await self.line(host, 'ERROR NO_REQUEST')

    async def denied(self, controller):
        await self.line(controller, 'ERROR NOT_ADMITTED')
        await self.line(controller, 'CLOSED')
        self.assertTrue(self.hits.empty())

    @staticmethod
    async def close_server(server):
        server.close()
        await server.wait_closed()

    @staticmethod
    async def close(writer):
        writer.close()
        with suppress(ConnectionError):
            await writer.wait_closed()

    async def exchange(self, host, controller):
        await self.line(host, 'HOST')
        ports = await self.line(controller, 'VIEW ')
        rd, wr = await asyncio.open_connection(LOOPBACK, int(ports[1]))
        self.addAsyncCleanup(self.close, wr)
        wr.write(b'fixture echo')
        await wr.drain()
        self.assertEqual(await asyncio.wait_for(rd.readexactly(12), 3), b'fixture echo')
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 3), 'open')
        await self.send(host, 'END')
        await self.line(host, 'CLOSED')
        await self.line(controller, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(rd.read(), 3), b'')
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 3), 'closed')

    async def test_device_names_only_in_success_events_of_the_authenticated_channel(self):
        host_code, host_cfg = await self.config('named-host')
        client_code, client_cfg = await self.config('named-client')
        encode = lambda text: base64.b64encode(text.encode('utf-8')).decode('ascii')
        host_name, client_name = '工作站 一', '工作站 二'
        host = await self.launch(host_cfg, 'READY ', name=host_name)
        client = await self.launch(client_cfg, 'READY ', name=client_name)
        await self.send(client, f'CONNECT {host_code} -')
        await self.line(host, f'REQUEST {client_code}')
        await self.send(host, 'REJECT')
        await self.line(host, 'CLOSED')
        await self.denied(client)
        await self.send(client, f'CONNECT {host_code} -')
        await self.line(host, f'REQUEST {client_code}')
        await self.send(host, 'ACCEPT')
        host_meta = await self.line(host, 'HOST ')
        view = await self.line(client, 'VIEW ')
        self.assertEqual(len(view), 6)
        self.assertEqual(host_meta, [client_code, self.profile_pin(client_cfg), encode(client_name)])
        self.assertEqual(view[3:], [host_code, self.profile_pin(host_cfg), encode(host_name)])
        rd, wr = await asyncio.open_connection(LOOPBACK, int(view[1]))
        self.addAsyncCleanup(self.close, wr)
        wr.write(b'fixture echo')
        await wr.drain()
        self.assertEqual(await asyncio.wait_for(rd.readexactly(12), 3), b'fixture echo')
        await self.send(host, 'END')
        await self.line(host, 'CLOSED')
        await self.line(client, 'CLOSED')
        self.assertEqual(await asyncio.wait_for(rd.read(), 3), b'')

    @staticmethod
    def profile_pin(settings):
        filename = json.loads(settings.read_text(encoding='ascii'))['tls']['cert']
        certificate = x509.load_pem_x509_certificate(settings.with_name(filename).read_bytes())
        return hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()

    async def test_independent_identities_password_and_approval_gate_real_attachments(self):
        host_code, host_cfg = await self.config('host')
        controller_code, controller_cfg = await self.config('controller')
        host = await self.launch(host_cfg)
        controller = await self.launch(controller_cfg)
        await self.send(controller, f'CONNECT {host_code} 012345')
        await self.denied(controller)  # inbound is disabled by default
        await self.enable(host)
        await self.send(controller, f'CONNECT {host_code} 543210')
        await self.denied(controller)
        await self.send(controller, f'CONNECT {host_code} 012345')
        await self.exchange(host, controller)
        await self.send(controller, f'CONNECT {host_code} -')
        await self.line(host, f'REQUEST {controller_code}')
        self.assertTrue(self.hits.empty())
        await self.send(host, 'REJECT')
        await self.denied(controller)
        await self.line(host, 'CLOSED')
        await self.send(controller, f'CONNECT {host_code} -')
        await self.line(host, f'REQUEST {controller_code}')
        await self.send(controller, 'END')
        await self.line(controller, 'CLOSED')
        await self.line(host, 'CLOSED')
        await self.send(host, 'ACCEPT')
        await self.line(host, 'ERROR NO_REQUEST')
        self.assertTrue(self.hits.empty())
        await self.send(controller, f'CONNECT {host_code} -')
        await self.line(host, f'REQUEST {controller_code}')
        self.assertTrue(self.hits.empty())
        await self.send(host, 'ACCEPT')
        await self.exchange(host, controller)

    async def test_password_disabled_leaves_approve_and_reject_available(self):
        host_code, host_cfg = await self.config('host')
        controller_code, ctl_cfg = await self.config('controller')
        host, controller = await self.launch(host_cfg), await self.launch(ctl_cfg)
        await self.enable(host)
        await self.send(host, 'PASSWORD -')
        await self.send(host, 'ACCEPT')  # local IPC ordering barrier, no outstanding request
        await self.line(host, 'ERROR NO_REQUEST')
        await self.send(controller, f'CONNECT {host_code} 012345')
        await self.denied(controller)
        for accepted in (False, True):
            await self.send(controller, f'CONNECT {host_code} -')
            await self.line(host, f'REQUEST {controller_code}')
            self.assertTrue(self.hits.empty())
            await self.send(host, 'ACCEPT' if accepted else 'REJECT')
            if accepted:
                await self.exchange(host, controller)
            else:
                await self.denied(controller)
                await self.line(host, 'CLOSED')

    @staticmethod
    def certificate_paths(settings):
        tls = json.loads(settings.read_text(encoding='ascii'))['tls']
        return tuple(settings.parent / tls[name] for name in ('cert', 'key'))

    async def address_of(self, code):
        target = int((self.root / code).read_text(encoding='ascii'))
        return await lan_discovery.resolve(code, listen_address=LOOPBACK, timeout=0.3, target=(LOOPBACK, target))

    @staticmethod
    async def read_exact(reader, size):
        return await asyncio.wait_for(reader.readexactly(size), 3)

    async def raw_tls(self, endpoint):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.set_alpn_protocols(['rtc-lan-auto/2'])
        reader, writer = await asyncio.wait_for(asyncio.open_connection(
            *endpoint, ssl=ctx, server_hostname='', ssl_shutdown_timeout=1), 3)
        self.addAsyncCleanup(self.close, writer)
        message = await self.read_exact(reader, 37)
        self.assertEqual(message[:5], b'RCL2N')
        return reader, writer, message[5:]

    def proof(self, settings, nonce, writer, *, signing_settings=None):
        cert, _ = self.certificate_paths(settings)
        _, key = self.certificate_paths(signing_settings or settings)
        der = x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(serialization.Encoding.DER)
        signer = serialization.load_pem_private_key(key.read_bytes(), password=None)
        server = writer.get_extra_info('ssl_object').getpeercert(binary_form=True)
        transcript = (b'RemoteClientLanTrial/auto-client-proof/2' + bytes(1) + nonce
                      + hashlib.sha256(server).digest() + hashlib.sha256(der).digest())
        return b'RCL2S' + len(der).to_bytes(2, 'big') + der + signer.sign(transcript)

    async def raw_request(self, endpoint, settings, wire):
        reader, writer, nonce = await self.raw_tls(endpoint)
        writer.write(self.proof(settings, nonce, writer))
        await writer.drain()
        self.assertEqual(await self.read_exact(reader, 5), b'RCL2I')
        writer.write(wire)
        await writer.drain()
        return reader, writer

    async def eof(self, reader):
        self.assertEqual(await asyncio.wait_for(reader.read(1), 3), b'')

    async def test_wrong_tls_leaf_emits_no_client_cert_proof_or_password(self):
        requested, _ = await self.config('expected')
        _, wrong = await self.config('wrong identity')
        _, sender = await self.config('sender')
        controller = await self.launch(sender)
        result = asyncio.get_running_loop().create_future()

        async def observe(reader, writer):
            client_cert = writer.get_extra_info('ssl_object').getpeercert(binary_form=True)
            try:
                writer.write(b'RCL2N' + os.urandom(32))
                await writer.drain()
                result.set_result((client_cert, await reader.read(1)))
            except ConnectionError:
                result.set_result((client_cert, b''))
            finally:
                await self.close(writer)

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.set_alpn_protocols(['rtc-lan-auto/2'])
        ctx.load_cert_chain(*self.certificate_paths(wrong))
        cert, _ = self.certificate_paths(sender)
        ctx.load_verify_locations(cafile=str(cert))
        ctx.verify_mode = ssl.CERT_OPTIONAL
        impostor = await asyncio.start_server(observe, LOOPBACK, 0, ssl=ctx, ssl_shutdown_timeout=1)
        self.addAsyncCleanup(self.close_server, impostor)
        advert = await lan_discovery.start(code=requested, address=LOOPBACK,
                                           port=impostor.sockets[0].getsockname()[1], discovery_port=0)
        self.addCleanup(advert.close)
        (self.root / requested).write_text(str(advert.get_extra_info('sockname')[1]), encoding='ascii')
        await self.send(controller, f'CONNECT {requested} 012345')
        await self.denied(controller)
        self.assertEqual(await asyncio.wait_for(result, 3), (None, b''))

    async def test_only_fresh_proof_can_reach_open_and_legacy_frames_never_enter(self):
        code, settings = await self.config('host')
        _, sender = await self.config('sender')
        _, other = await self.config('other')
        host = await self.launch(settings)
        await self.enable(host)
        endpoint = await self.address_of(code)
        open_request = b'RCL2O' + code.encode('ascii') + b'A'
        reader, writer, first = await self.raw_tls(endpoint)
        proof = self.proof(sender, first, writer)
        writer.write(proof + b'RCL1O310000001A')
        await writer.drain()
        self.assertEqual(await self.read_exact(reader, 5), b'RCL2I')
        await self.eof(reader)
        for kind in ('missing', 'oversize', 'wrong-key', 'replay'):
            with self.subTest(kind=kind):
                reader, writer, nonce = await self.raw_tls(endpoint)
                self.assertNotEqual(first, nonce)
                bad = {'missing': b'', 'oversize': b'RCL2S' + bytes([255, 255]), 'replay': proof,
                       'wrong-key': self.proof(sender, nonce, writer, signing_settings=other)}[kind]
                writer.write(bad + open_request)
                await writer.drain()
                await self.eof(reader)
                await self.send(host, 'ACCEPT')
                await self.line(host, 'ERROR NO_REQUEST')
                self.assertTrue(self.hits.empty())

    async def test_attachments_require_current_token_and_proved_owner(self):
        code, settings = await self.config('host')
        _, sender = await self.config('sender')
        _, other = await self.config('other')
        host = await self.launch(settings)
        await self.enable(host)
        endpoint = await self.address_of(code)
        opening = b'RCL2O' + code.encode('ascii') + b'P012345'
        idle, _ = await self.raw_request(endpoint, sender, b'RCL2A' + bytes(32) + bytes([1]))
        await self.eof(idle)
        self.assertTrue(self.hits.empty())

        async def grant():
            reader, _ = await self.raw_request(endpoint, sender, opening)
            data = await self.read_exact(reader, 37)
            self.assertEqual(data[:5], b'RCL2G')
            await self.line(host, 'HOST')
            return reader, data[5:]

        first, old = await grant()
        await self.send(host, 'END')
        await self.line(host, 'CLOSED')
        await self.eof(first)
        _, current = await grant()
        self.assertNotEqual(old, current)
        for identity, token in ((sender, old), (other, current)):
            denied, _ = await self.raw_request(endpoint, identity, b'RCL2A' + token + bytes([1]))
            await self.eof(denied)
            self.assertTrue(self.hits.empty())
        attached, _ = await self.raw_request(endpoint, sender, b'RCL2A' + current + bytes([1]))
        self.assertEqual(await self.read_exact(attached, 5), b'RCL2T')
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 3), 'open')
        await self.send(host, 'END')
        await self.line(host, 'CLOSED')
        await self.eof(attached)
        self.assertEqual(await asyncio.wait_for(self.hits.get(), 3), 'closed')

    async def test_auto_rate_limits_cover_password_and_approval_across_identities(self):
        code, settings = await self.config('host')
        identities = [(await self.config(str(i)))[1] for i in range(5)]
        host = await self.launch(settings)
        await self.enable(host)
        endpoint = await self.address_of(code)
        opening = b'RCL2O' + code.encode('ascii')

        async def denied(identity, mode):
            reader, _ = await self.raw_request(endpoint, identity, opening + mode)
            await self.eof(reader)
            self.assertTrue(self.hits.empty())

        for i, identity in enumerate(identities[:4]):
            # One admitted request establishes that a different identity still
            # works after the first identity exhausts its allowance.
            if i == 1:
                reader, _ = await self.raw_request(endpoint, identity, opening + b'P012345')
                self.assertEqual((await self.read_exact(reader, 37))[:5], b'RCL2G')
                await self.line(host, 'HOST')
                await self.send(host, 'END')
                await self.line(host, 'CLOSED')
            for _ in range(4 if i == 1 else 5):
                await denied(identity, b'P543210')
            if i == 0:
                await denied(identity, b'P012345')
                await denied(identity, b'A')
        await denied(identities[4], b'P012345')
        await denied(identities[4], b'A')
        await self.send(host, 'ACCEPT')
        await self.line(host, 'ERROR NO_REQUEST')

    async def test_configured_code_must_match_the_local_leaf(self):
        code, settings = await self.config('host')
        other, _ = await self.config('other')
        cfg = json.loads(settings.read_text(encoding='ascii'))
        cfg['device_code'] = other
        settings.write_text(json.dumps(cfg), encoding='ascii')
        proc = await self.launch(settings, 'ERROR BAD_CONFIG')
        self.assertEqual(await asyncio.wait_for(proc.wait(), 3), 2)
        self.assertFalse((self.root / other).exists())
        self.assertFalse((self.root / code).exists())


if __name__ == '__main__':
    unittest.main()
