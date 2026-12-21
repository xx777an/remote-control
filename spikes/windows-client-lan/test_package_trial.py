"""Candidate safety contracts: private build artifacts must stay out of the ZIP."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

import package_trial as pkg


class CandidateZip(unittest.TestCase):
    def test_existing_candidate_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            archive = root / 'RemoteClientLanTrial-qa.zip'
            archive.write_bytes(b'rollback')
            build = root / 'validated.tmp'
            build.write_bytes(b'candidate')
            with self.assertRaises(FileExistsError):
                pkg.publish_candidate(build, archive)
            self.assertEqual(archive.read_bytes(), b'rollback')

    def test_publishes_only_when_destination_is_new(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            archive = root / 'RemoteClientLanTrial-qa.zip'
            build = root / 'validated.tmp'
            with zipfile.ZipFile(build, 'x') as out:
                out.writestr('RemoteClientLanTrial/README.txt', b'note')
            pkg.publish_candidate(build, archive)
            with zipfile.ZipFile(archive) as out:
                self.assertIsNone(out.testzip())
                self.assertEqual(out.read('RemoteClientLanTrial/README.txt'), b'note')

    def test_viewer_folder_does_not_contribute_fixture_files(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            view, stage = root / 'artifacts', root / 'stage'
            view.mkdir()
            for name in ('ffdec_client.exe', 'avcodec-62.dll', 'event.exe', 'arbitrary.dll', 'device.key', 'ui-viewer.log'):
                (view / name).write_bytes(name.encode())
            pkg.stage_viewer(view, stage)
            self.assertEqual({x.name for x in stage.iterdir()}, {'ffdec_client.exe', 'avcodec-62.dll'})

    def test_identity_runtime_is_self_contained_and_has_no_package_startup_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            runtime = stage / 'runtime'
            runtime.mkdir()
            with zipfile.ZipFile(pkg.ROOT / 'tmp/python-3.14.7-embed-amd64.zip') as z:
                z.extractall(runtime)
            pkg.stage_identity_runtime(runtime)
            (stage / 'lan_auto_identity.py').write_bytes((pkg.HERE / 'lan_auto_identity.py').read_bytes())
            self.assertEqual([p.name for p in runtime.glob('*._pth')], ['python314._pth'])
            self.assertFalse(list(runtime.glob('*.pth')))
            self.assertFalse(list(runtime.rglob('*.key')))
            subprocess.run([str(runtime / 'python.exe'), '-B', '-I', '-c', 'import win32crypt; assert callable(win32crypt.CryptProtectData)'],
                           cwd=stage, timeout=10, check=True)
            pkg.check_extracted_identity(stage)
