"""Private Win32 WndProc -> trusted fixture pipe -> pinned reverse publisher."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass, replace
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'tools'))
import rtc_drop as drop
from rtc_drop_reverse import receive_release


class HandleInfo(C.Structure):
    _fields_ = [('attributes', W.DWORD), ('creation', W.FILETIME),
                ('access', W.FILETIME), ('write', W.FILETIME), ('volume', W.DWORD),
                ('size_high', W.DWORD), ('size_low', W.DWORD), ('links', W.DWORD),
                ('index_high', W.DWORD), ('index_low', W.DWORD)]


def identity(pin_path):
    # Query the already pinned canonical path, not a new coordinate lookup.
    k32 = C.WinDLL('kernel32', use_last_error=True)
    info_fn = k32.GetFileInformationByHandle
    info_fn.argtypes = [W.HANDLE, C.POINTER(HandleInfo)]
    info_fn.restype = W.BOOL
    handle = drop.wire._open_handle(pin_path.rstrip(chr(92)), 0x80, 3, None, 3, 0x02200000, None)
    if handle == drop.wire._INVALID_HANDLE:
        raise C.WinError(C.get_last_error())
    try:
        data = HandleInfo()
        if not info_fn(handle, C.byref(data)):
            raise C.WinError(C.get_last_error())
        return data.volume, (data.index_high << 32) | data.index_low
    finally:
        drop.wire._close_handle(handle)


@dataclass(frozen=True)
class Arm:
    generation: int
    hwnd: int
    volume: int
    file: int
    left: int
    top: int
    right: int
    bottom: int


@dataclass(frozen=True)
class Release:
    generation: int
    hwnd: int
    volume: int
    file: int
    x: int
    y: int


class NativePublication(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        cls.scratch.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix='rtc-overlay-build-', dir=cls.scratch)
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name) / 'overlay_fixture.exe'
        compiler = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
        flags = ['-DOVERLAY_BASELINE'] if BASELINE else []
        subprocess.run([str(compiler), '-target', 'x86_64-w64-mingw32', '-std=c++20',
                        '-fuse-ld=lld', '-Wall', '-Wextra', '-Werror', '-static', '-municode',
                        *flags, str(HERE / 'overlay_fixture.cpp'), '-luser32', '-lgdi32',
                        '-o', str(cls.exe)], timeout=60, check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='rtc-overlay-publish-', dir=self.scratch)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.other, self.target, self.mailbox = (self.root / name for name in ('AAAA', 'ZZZZ', 'mailbox'))
        for path in (self.other, self.target, self.mailbox):
            path.mkdir()
        self.pin = self.enterContext(drop.pin_directory(self.target))
        self.bound_identity = identity(self.pin)
        child = subprocess.run([str(self.exe), str(self.root), '', 'integration'],
                               timeout=15, capture_output=True, text=True)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        records = {}
        for line in child.stdout.splitlines():
            kind, _, data = line.partition(' ')
            if kind in ('ARM', 'RELEASE'):
                self.assertNotIn(kind, records, child.stdout)
                records[kind] = tuple(map(int, data.split()))
            if kind == 'CAPTURE' and self._testMethodName == 'test_native_receipt_publishes_only_to_bound_object':
                print(line, flush=True)
        self.assertEqual(set(records), {'ARM', 'RELEASE'}, child.stdout)
        self.arm = Arm(*records['ARM'])
        self.release = Release(*records['RELEASE'])
        self.assertEqual((self.arm.generation, self.release.x, self.release.y), (2, 90, 92))
        self.unused = True
        self.live = True

    async def publish(self, receipt, entries, read, grant):
        # Fixture protocol is trusted child stdout, not authentication of arbitrary Win32 messages.
        a = self.arm
        if (not self.unused or not self.live or not a.hwnd or
                (receipt.generation, receipt.hwnd, receipt.volume, receipt.file) !=
                (a.generation, a.hwnd, *self.bound_identity) or
                (a.volume, a.file) != self.bound_identity or
                not (a.left <= receipt.x < a.right and a.top <= receipt.y < a.bottom)):
            raise ValueError('invalid native release receipt')
        self.unused = False
        await receive_release(self.mailbox, self.target, entries, read, lambda: self.live,
                              grant, lambda: self.live)

    def check_files(self, expected):
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()}, expected)
        self.assertEqual(list(self.other.iterdir()), [])
        self.assertEqual(list(self.mailbox.iterdir()), [])
        self.assertCountEqual(list(self.root.iterdir()), [self.other, self.target, self.mailbox])

    async def unexpected(self, *_):
        self.fail('must reject before body read or commit grant')

    async def test_native_receipt_publishes_only_to_bound_object(self):
        body = b'payload from the fixture range reader'
        reads = []

        async def read(index, offset, count):
            self.assertEqual(index, 0)
            self.assertEqual(list(self.target.iterdir()), [])
            with self.assertRaises(PermissionError):
                self.target.rename(self.root / 'moved')
            reads.append((offset, count))
            return body[offset:offset + count]

        async def grant():
            self.assertFalse((self.target / 'copy.txt').exists())
            self.assertFalse((self.target / 'empty.txt').exists())
            return True

        entries = [('copy.txt', len(body)), ('empty.txt', 0)]
        await self.publish(self.release, entries, read, grant)
        self.assertEqual(reads, [(0, len(body))])
        self.check_files({'copy.txt': body, 'empty.txt': b''})
        with self.assertRaisesRegex(ValueError, 'invalid native release'):
            await self.publish(self.release, entries, self.unexpected, self.unexpected)

    async def test_stale_or_tampered_receipt_never_reads_or_grants(self):
        r = self.release
        for bad in (replace(r, generation=r.generation - 1), replace(r, hwnd=r.hwnd + 1),
                    replace(r, volume=r.volume ^ 1), replace(r, file=r.file ^ 1),
                    replace(r, x=self.arm.right), replace(r, y=self.arm.top - 1)):
            with self.subTest(receipt=bad), self.assertRaisesRegex(ValueError, 'invalid native release'):
                await self.publish(bad, [('copy.txt', 1)], self.unexpected, self.unexpected)
        self.check_files({})

    async def test_revoked_receipt_never_reads_or_grants(self):
        self.live = False
        with self.assertRaisesRegex(ValueError, 'invalid native release'):
            await self.publish(self.release, [('copy.txt', 1)], self.unexpected, self.unexpected)
        self.check_files({})

    async def test_denied_grant_leaves_no_final_or_staged_file(self):
        reads = []

        async def read(*args):
            reads.append(args)
            return b'x'

        async def deny():
            self.assertTrue(reads)
            self.assertFalse((self.target / 'copy.txt').exists())
            return False

        with self.assertRaisesRegex(ValueError, 'not authorized'):
            await self.publish(self.release, [('copy.txt', 1)], read, deny)
        self.check_files({})

    async def test_existing_name_keeps_original_without_read_or_grant(self):
        (self.target / 'same.txt').write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            await self.publish(self.release, [('same.txt', 1)], self.unexpected, self.unexpected)
        self.check_files({'same.txt': b'original'})

    async def test_late_collision_rolls_back_first_rename_without_overwrite(self):
        async def grant():
            (self.target / 'same.txt').write_bytes(b'late arrival')
            return True

        with self.assertRaises(FileExistsError):
            await self.publish(self.release, [('first.txt', 0), ('same.txt', 0)], self.unexpected, grant)
        self.check_files({'same.txt': b'late arrival'})


BASELINE = False
if __name__ == '__main__':
    if '--baseline' in sys.argv:
        sys.argv.remove('--baseline')
        BASELINE = True
    unittest.main(verbosity=2)
