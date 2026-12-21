"""No peer, actual display or user input is needed for these tests."""
import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import probe_forward_drop_pair_auto as qa
from probe_lan_attachments import CODES, config, make_identities


class PointTests(unittest.TestCase):
    def test_inverse_uses_real_picture_origin_and_exact_forward_math(self):
        point = (0, 1920, 1080, 611, 400)
        client, mapped = qa.aim_point((0, 79, 320, 259), point)
        self.assertEqual(client, (102, 146))
        self.assertEqual(mapped, (0, 1920, 1080, 612, 402))

    def test_shell_receipt_requires_bounded_interior_point_and_safe_samples(self):
        self.assertEqual(qa.shell_point({'video': [1920, 1080], 'point': [611, 399], 'safeCount': 3}),
                         (0, 1920, 1080, 611, 399))
        for receipt in ({'video': [1921, 1080], 'point': [611, 399], 'safeCount': 4},
                        {'video': [1920, 1080], 'point': [1920, 399], 'safeCount': 4},
                        {'video': [1920, 1080], 'point': [611, 399], 'safeCount': 2}):
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                qa.shell_point(receipt)


@unittest.skipUnless(os.name == 'nt', 'native staged rename and mailbox clock require Windows')
class RealBackendLoopback(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_mailbox_to_pinned_tls_and_native_publish_without_overwrite(self):
        archive = qa.ARCHIVE
        scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        with tempfile.TemporaryDirectory(prefix='lan-drop-local-', dir=scratch) as work:
            root = Path(work).resolve()
            bundle = await asyncio.to_thread(qa.extract_pinned, archive, root)
            for f in (Path(qa.__file__), qa.HERE / 'forward_drop_qa_host.py'):
                shutil.copy2(f, bundle)
            # Exercise the actual embeddable interpreter, including its ._pth
            # import restriction. Disposable scratch must refuse worker mode.
            worker = await asyncio.to_thread(subprocess.run,
                [str(bundle / 'runtime/python.exe'), '-I', '-B', str(bundle / Path(qa.__file__).name),
                 '--receiver-worker'], cwd=bundle, timeout=7, capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertNotEqual(worker.returncode, 0)
            self.assertIn(b'not a trial tag', worker.stderr)
            self.assertFalse((bundle / 'qa-results').exists())
            lan = qa.load_backend(bundle)
            self.addCleanup(qa.unload_backend, lan)
            listeners = [socket.socket(socket.AF_INET, socket.SOCK_STREAM) for _ in CODES]
            for listener in listeners:
                self.addCleanup(listener.close)
                listener.bind(('127.0.0.1', 0))
            ports = dict(zip(CODES, (s.getsockname()[1] for s in listeners)))
            await asyncio.to_thread(make_identities, root)
            paths = [config(root, code, peer, ports, {}) for code, peer in zip(CODES, reversed(CODES))]
            devices = [qa.backend(lan, path, '127.0.0.1', '127.0.0.1', pristine=False) for path in paths]
            (host, host_events), (controller, controller_events) = devices
            target, mailbox = root / 'target', root / 'mailbox'
            target.mkdir()
            mailbox.mkdir()
            source = root / qa.fixture_name('lan-01234567')
            source.write_bytes(qa.BODY)
            other = root / 'other.bin'
            other.write_bytes(qa.BODY)
            controller.cfg.drop.mailbox = mailbox
            notes = []
            mapped = (0, 640, 360, 188, 116)
            session = host.cfg.drop.module
            seen = []

            async def fixture_resolve(helper, point):
                seen.append(point)
                return target if point == mapped else root

            def fixture_record(path, point, *, age_ms=0):
                # Explicitly a test-only RDP1 writer. The runnable controller never serializes RDP1.
                wide = str(path).encode('utf-16le')
                wire = session.drop
                raw = (wire.HEADER.pack(qa.tick() - age_ms, 0x31504452, *point, 1) +
                       wire.U32.pack(len(wide) // 2) + wide)
                stage = mailbox / 'test-record'
                stage.write_bytes(raw)
                stage.rename(mailbox / 'pending')
                return mapped

            with patch.object(session, 'resolve_on_host', fixture_resolve):
                with qa.receiver_guard(session, target, source.name, notes.append):
                    async with asyncio.timeout(15), qa.host_server(lan, host, sock=listeners[0]):
                        async with qa.controller_run(lan, controller, controller_events, source) as watch:
                            host.command(['PASSWORD', '000000'])
                            controller.command(['CONNECT', CODES[0], '-'])
                            await qa.expect(host_events, 'REQUEST', CODES[1])
                            self.assertFalse(list(mailbox.iterdir()))
                            host.command(['ACCEPT'])
                            await qa.expect(host_events, 'HOST')
                            proxies = await watch.ready()
                            self.assertEqual(len(proxies), 3)
                            for path, point, age, expected in (
                                (other, mapped, 0, 'DROP_REJECTED'),
                                (source, (*mapped[:4], mapped[4] + 1), 0, 'DROP_REJECTED'),
                                (source, mapped, 20000, 'DROP_REJECTED'),
                                (source, mapped, 0, 'DROP_COPIED'),
                                (source, mapped, 0, 'DROP_REJECTED'),
                            ):
                                status = await watch.drop(lambda: fixture_record(path, point, age_ms=age))
                                self.assertEqual(status, expected)
                            self.assertEqual(seen, [mapped, mapped])
                            self.assertEqual(notes, ['ARMED', 'MATCH_RESOLVER', 'MATCH_RESOLVER'])
                            self.assertEqual(source.read_bytes(), qa.BODY)
                            self.assertEqual(list(target.iterdir()), [target / source.name])
                            self.assertEqual((target / source.name).read_bytes(), qa.BODY)
                            lease = host.lease
                            await watch.end()
                            await qa.expect(host_events, 'CLOSED')
                            qa.check_closed(lease)
                            self.assertFalse(list(mailbox.iterdir()))
            await qa.refused(ports[CODES[0]])



if __name__ == '__main__':
    unittest.main()
