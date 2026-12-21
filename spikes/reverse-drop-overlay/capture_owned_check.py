"""Isolated viewer WndProc -> synchronous marker receipt -> pinned publisher."""
import os
import socket
import subprocess
import sys
import tempfile
import unittest

import integration_check as prior

HERE = prior.HERE
ROOT = HERE.parents[1]
VIEWER = ROOT / 'spikes/005-video/cpp/vpldec'
BASELINE = False


class CaptureOwned(prior.NativePublication):
    @classmethod
    def setUpClass(cls):
        cls.scratch = prior.Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        build = tempfile.TemporaryDirectory(prefix='rtc-capture-owned-build-', dir=cls.scratch)
        cls.addClassCleanup(build.cleanup)
        shadow = prior.Path(build.name)
        cls.exe = shadow / 'capture_owned.exe'
        # Copy the real WndProc unchanged. Splice exactly one sink expression out
        # of the handoff copy; all capture, ownership, and lifecycle gates stay intact.
        (shadow / 'main_ff.cpp').write_bytes((VIEWER / 'main_ff.cpp').read_bytes())
        header = (VIEWER / 'reverse_drag_handoff.hpp').read_bytes()
        original = b'reverse_box.publish_drop(reverse_gesture.id, point)'
        assert header.count(original) == 1
        new = b'capture_owned_release(h, reverse_gesture.id, point)'
        (shadow / 'reverse_drag_handoff.hpp').write_bytes(header.replace(original, new))
        wh = prior.Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler'
        cls.ff = cls.scratch / 'ffm/ffmpeg-master-latest-win64-gpl-shared'
        subprocess.run([str(wh / 'bin/clang++.exe'), '-target', 'x86_64-w64-mingw32',
            '-std=c++20', '-fms-extensions', '-fuse-ld=lld', '-municode', '-static', '-O2',
            '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections',
            '-Wno-format', *(['-DCAPTURE_OWNED_BASELINE'] if BASELINE else []),
            *('-I' + str(p) for p in (shadow, VIEWER, ROOT/'tools/vendor/libvpl/api', wh/'include', cls.ff/'include')),
            '-L'+str(cls.ff/'lib'), str(HERE/'capture_owned_fixture.cpp'), '-o', str(cls.exe),
            '-lavcodec', '-lavutil', '-ld3d11', '-ldxgi', '-ld3dcompiler_47', '-ldxguid', '-lole32',
            '-loleaut32', '-luuid', '-lwinmm', '-lwinhttp', '-lws2_32', '-limm32', '-luser32',
            '-lgdi32', '-lshell32'], check=True, timeout=90)

    def setUp(self):
        if self._testMethodName != 'test_viewer_rejection_and_ordinary_input':
            self.run_case('valid')

    def run_case(self, scenario):
        temp = tempfile.TemporaryDirectory(prefix='rtc-capture-owned-publish-', dir=self.scratch)
        self.addCleanup(temp.cleanup)
        self.root = prior.Path(temp.name)
        self.other, self.target, self.mailbox = (self.root / name for name in ('AAAA', 'ZZZZ', 'mailbox'))
        for p in (self.other, self.target, self.mailbox):
            p.mkdir()
        ready = self.mailbox / 'ready'
        ready.touch()
        self.pin = self.enterContext(prior.drop.pin_directory(self.target))
        self.bound_identity = prior.identity(self.pin)
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            s.listen()
            args = [str(self.exe), str(s.getsockname()[1]), str(self.mailbox), str(self.target), scenario]
            child = subprocess.run(args, env=dict(os.environ, RTC_REVERSE_DRAG_EXPERIMENTAL='1',
                RTC_DROP_MAILBOX=str(self.mailbox), PATH=str(self.ff/'bin')+os.pathsep+os.environ['PATH']),
                capture_output=True, text=True, timeout=12)
            self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
            s.settimeout(2)
            with s.accept()[0] as peer:
                peer.settimeout(2)
                with peer.makefile('rb') as stream:
                    lines = stream.read().splitlines()
        expected_wire = [b'p 937 1328', b'b 0 d', b'p 1171 1406', b'b 0 u'] if scenario == 'inside' else []
        self.assertEqual(lines, expected_wire)
        self.assertEqual(list(self.mailbox.iterdir()), [ready])
        ready.unlink()
        records = {}
        for line in child.stdout.splitlines():
            kind, _, data = line.partition(' ')
            if kind in ('ARM', 'RELEASE'):
                self.assertNotIn(kind, records)
                records[kind] = tuple(map(int, data.split()))
        self.assertEqual(set(records), {'ARM', 'RELEASE'} if scenario == 'valid' else
                         set() if scenario == 'inside' else {'ARM'}, child.stdout)
        if scenario == 'valid':
            self.arm = prior.Arm(*records['ARM'])
            self.release = prior.Release(*records['RELEASE'])
            self.assertEqual((self.arm.generation, self.release.x, self.release.y), (1, 90, 92))
            self.live = self.unused = True
        self.check_files({})

    def test_viewer_rejection_and_ordinary_input(self):
        for case in ('stale', 'hidden', 'obscured', 'outside', 'capture_lost', 'stream_changed', 'inside'):
            with self.subTest(case=case):
                self.run_case(case)
                print('PASS', case, flush=True)


if __name__ == '__main__':
    if '--baseline' in sys.argv:
        sys.argv.remove('--baseline')
        BASELINE = True
    unittest.main(verbosity=2)
