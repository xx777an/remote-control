import asyncio
import hashlib
from pathlib import Path
import shutil
import ssl
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

import clipboard_text as clip


class Clipboard:
    def __init__(self, initial):
        self.value = initial
        self.update = None
        self.applied = []

    def copy(self, value):
        self.value = self.update = value

    def baseline(self):
        self.update = None

    def poll(self):
        value, self.update = self.update, None
        return value

    def apply(self, value):
        self.value = value
        self.applied.append(value)
        return True


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_bidirectional_unicode_only_after_connect(self):
        a, b = Clipboard('old A'), Clipboard('old B')
        entered = asyncio.Event()
        server_done = asyncio.Event()

        async def accept(reader, writer):
            try:
                entered.set()
                await clip.exchange(reader, writer, b)
            finally:
                server_done.set()

        async with await asyncio.start_server(accept, '127.0.0.1', 0) as server:
            rd, wr = await asyncio.open_connection(*server.sockets[0].getsockname())
            task = asyncio.create_task(clip.exchange(rd, wr, a))
            try:
                await entered.wait()
                await asyncio.sleep(0.12)
                self.assertEqual((a.value, b.value), ('old A', 'old B'))
                first = 'S6.1 中文\r\nemoji: 🚀\t' * 100
                a.copy(first)
                await self.until(lambda: b.value == first)
                second = '被控端 → 主控端：复制成功 🌏'
                b.copy(second)
                await self.until(lambda: a.value == second)
                await asyncio.sleep(0.12)
                self.assertEqual((a.applied, b.applied), ([second], [first]))
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await asyncio.wait_for(server_done.wait(), 2)

    async def until(self, test):
        async with asyncio.timeout(2):
            while not test():
                await asyncio.sleep(0.01)

    async def test_payload_limits_and_strict_text(self):
        for wire in (struct.pack('!I', clip.MAX_TEXT + 1),
                     struct.pack('!I', 1) + b'\xff',
                     struct.pack('!I', 3) + b'a\x00b'):
            with self.subTest(wire=wire):
                rd = asyncio.StreamReader()
                rd.feed_data(wire)
                rd.feed_eof()
                with self.assertRaises(clip.InvalidFrame):
                    await clip.read_frame(rd)

    async def test_fragmented_text_and_heartbeat(self):
        rd = asyncio.StreamReader()
        wire = clip.frame('分片 🚀\r\n') + clip.frame(None)
        task = asyncio.create_task(clip.read_frame(rd))
        for byte in wire:
            rd.feed_data(bytes([byte]))
            await asyncio.sleep(0)
        self.assertEqual(await task, '分片 🚀\r\n')
        self.assertIsNone(await clip.read_frame(rd))


@unittest.skipUnless(shutil.which('openssl'), 'openssl required for ephemeral TLS fixtures')
class Trust(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)

        def openssl(*args):
            return subprocess.check_output(['openssl', *args], cwd=root, stderr=subprocess.PIPE)

        openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=Clip Test CA',
                '-keyout', 'ca.key', '-out', 'ca.pem', '-addext', 'basicConstraints=critical,CA:TRUE',
                '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
        cls.configs, cls.pins = {}, {}
        for name, role in (('listen', 'serverAuth'), ('connect', 'clientAuth')):
            config = root / f'{name}.ext'
            config.write_text(f'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage={role}\nsubjectAltName=DNS:clip.test\n', encoding='ascii')
            openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=clip.test',
                    '-keyout', f'{name}.key', '-out', f'{name}.csr')
            openssl('x509', '-req', '-in', f'{name}.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key',
                    '-CAcreateserial', '-days', '1', '-out', f'{name}.pem', '-extfile', config.name)
            cls.configs[name] = SimpleNamespace(mode=name, ca=str(root / 'ca.pem'),
                cert=str(root / f'{name}.pem'), key=str(root / f'{name}.key'))
            cls.pins[name] = hashlib.sha256(openssl('x509', '-in', f'{name}.pem', '-outform', 'DER')).hexdigest()

    async def test_mutual_tls_and_exact_pins(self):
        accepted = asyncio.Queue()
        peer = Clipboard('unchanged')

        async def accept(rd, wr):
            try:
                await clip.exchange(rd, wr, peer, expected_pin=self.pins['connect'])
            except OSError as exc:
                accepted.put_nowait(exc)
            else:
                accepted.put_nowait(None)

        async with await asyncio.start_server(accept, '127.0.0.1', 0,
                                              ssl=clip.tls_context(self.configs['listen'])) as server:
            addr = server.sockets[0].getsockname()
            ctx = clip.tls_context(self.configs['connect'])
            with self.assertRaises(ssl.SSLCertVerificationError):
                await asyncio.open_connection(*addr, ssl=ctx, server_hostname='wrong.test')
            no_cert = ssl.create_default_context(cafile=self.configs['connect'].ca)
            try:
                rd, wr = await asyncio.open_connection(*addr, ssl=no_cert, server_hostname='clip.test')
                try:
                    self.assertEqual(await asyncio.wait_for(rd.read(1), 2), b'')
                finally:
                    wr.close()
                    await wr.wait_closed()
            except (ssl.SSLError, ConnectionError):
                pass  # depending on TLS version, the alert arrives in handshake or read
            self.assertTrue(accepted.empty())
            rd, wr = await asyncio.open_connection(*addr, ssl=ctx, server_hostname='clip.test')
            with self.assertRaises(ssl.SSLError):
                await clip.exchange(rd, wr, Clipboard('local'), expected_pin='0' * 64)
            self.assertIsNone(await asyncio.wait_for(accepted.get(), 2))
            self.assertEqual(peer.applied, [])
            rd, wr = await asyncio.open_connection(*addr, ssl=ctx, server_hostname='clip.test')
            local = Clipboard('local')
            task = asyncio.create_task(clip.exchange(rd, wr, local, expected_pin=self.pins['listen']))
            try:
                await asyncio.sleep(0.1)
                for source, dest, text in ((local, peer, '中文 → 被控端 🚀'), (peer, local, '中文 → 主控端 🌏')):
                    source.copy(text)
                    async with asyncio.timeout(2):
                        while dest.value != text:
                            await asyncio.sleep(0.01)
            finally:
                task.cancel()
                result, = await asyncio.gather(task, return_exceptions=True)
                self.assertIsInstance(result, asyncio.CancelledError)
                self.assertIsNone(await asyncio.wait_for(accepted.get(), 2))


if __name__ == '__main__':
    unittest.main()
