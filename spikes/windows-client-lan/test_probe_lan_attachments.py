import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


PROBE = Path(__file__).with_name('probe_lan_attachments.py')
ARCHIVE = PROBE.parent / 'out/RemoteClientLanTrial-two-way-audio-drop-rebuild-qa.zip'


@unittest.skipUnless(os.name == 'nt', 'requires Windows')
class AttachmentProbe(unittest.TestCase):
    @unittest.skipUnless(shutil.which('openssl') and ARCHIVE.is_file(),
                         'requires OpenSSL and the local QA archive')
    def test_shipped_backends_relay_distinct_channel_payloads_until_end(self):
        run = subprocess.run([sys.executable, '-B', str(PROBE), str(ARCHIVE)],
                             capture_output=True, text=True, timeout=90)
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        report = json.loads(run.stdout)
        self.assertEqual(report['scope'], 'two devices on IPv4 loopback')
        self.assertEqual(report['leases'], 1)
        for channel in ('http', 'input', 'cursor'):
            with self.subTest(channel=channel):
                self.assertEqual(report['channels'][channel], 'bytes matched; both ends closed')
        self.assertEqual(report['channels']['clipboard'], 'Unicode matched both ways; both endpoints stopped')
        self.assertEqual(report['channels']['audio'], 'Opus bytes matched; both endpoints stopped')
        self.assertEqual(report['channels']['drop'], 'file matched; interrupted staging and mailbox removed')
        self.assertEqual(len(report['channels']), 6)
        self.assertTrue(report['proxy_ports_closed'])
        self.assertTrue(report['fixture_ports_closed'])
        self.assertTrue(report['scratch_removed'])

    def test_incomplete_bundle_fails_without_leaving_scratch(self):
        base = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='test-lan-attachments-', dir=base) as path:
            state = Path(path)
            archive = state / 'incomplete.zip'
            with zipfile.ZipFile(archive, 'w'):
                pass
            run = subprocess.run([sys.executable, '-B', str(PROBE), str(archive)], capture_output=True,
                                 text=True, timeout=15, env=dict(os.environ, LOCALAPPDATA=path))
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('incomplete QA bundle', run.stderr)
            self.assertFalse(run.stdout)
            self.assertEqual(list((state / 'hermes/cache/scratch').iterdir()), [])
