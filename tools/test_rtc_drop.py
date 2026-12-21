import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import rtc_drop


def record(tick, point, paths):
    body = bytearray(struct.pack('<Q7I', tick, 0x31504452, *point, len(paths)))
    for item in paths:
        raw = item.encode('utf-16-le')
        body.extend(struct.pack('<I', len(raw)//2) + raw)
    return bytes(body)


class DropContract(unittest.IsolatedAsyncioTestCase):
    def test_wire_sends_only_point_basenames_and_sizes(self):
        point = (2, 1920, 1080, 1919, 1079)
        spec = ('drop', 19, point, (('中文.bin', 123),))
        raw = rtc_drop.encode(spec)
        self.assertEqual(rtc_drop.decode(raw), spec)
        self.assertEqual(rtc_drop.decode(rtc_drop.encode(('result', 19, False))), ('result', 19, False))
        for bad in (raw[:-1], raw+b'x'):
            with self.assertRaises(ValueError):
                rtc_drop.decode(bad)
        with self.assertRaises(ValueError):
            rtc_drop.encode(('drop', 19, point, (('C:/test/remote.bin', 123),)))

    def test_mailbox_preserves_unicode_and_rejects_stale_or_outside_frame(self):
        point = (2, 1920, 1080, 1919, 1079)
        path = str(Path('C:/test')/'中文-🚀.bin')
        data = record(3456, point, [path])
        self.assertEqual(rtc_drop.parse_mailbox(data, 3500), (point, (path,)))
        for bad, now in [(data, 7000), (data, 3000), (data+b'x', 3500),
                         (record(3456, (2, 1920, 1080, 1920, 0), [path]), 3500)]:
            with self.assertRaises(ValueError):
                rtc_drop.parse_mailbox(bad, now)

    async def test_receive_writes_exact_target_without_overwriting(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            selected = root / 'subfolder'
            selected.mkdir()
            data = b'abc' * 200000
            async def read(index, off, count):
                return data[off:off+count]
            await rtc_drop.receive_batch(selected, (('中文.bin', len(data)), ('empty.txt', 0)), read)
            self.assertEqual((selected/'中文.bin').read_bytes(), data)
            self.assertEqual((selected/'empty.txt').read_bytes(), b'')
            self.assertFalse((root/'中文.bin').exists())
            with self.assertRaises(FileExistsError):
                await rtc_drop.receive_batch(selected, (('中文.bin', 1),), read)
            self.assertEqual((selected/'中文.bin').read_bytes(), data)

    async def test_interrupted_copy_does_not_publish_partial_file(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            async def read(index, off, count):
                return b''
            with self.assertRaises(OSError):
                await rtc_drop.receive_batch(root, (('broken.bin', 3),), read)
            self.assertEqual(list(root.iterdir()), [])

    async def test_rejects_path_and_reparse_destination(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / 'real'
            target.mkdir()
            (target / 'nested').mkdir()
            link = root / 'link'
            async def read(*args):
                self.fail('must not read data for unsafe destination')
            with self.assertRaises(ValueError):
                await rtc_drop.receive_batch(target, (('../bad', 3),), read)
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError as e:
                self.skipTest(str(e))
            with self.assertRaises((ValueError, OSError)):
                await rtc_drop.receive_batch(link, (('safe.bin', 3),), read)
            with self.assertRaises((ValueError, OSError)):
                await rtc_drop.receive_batch(link / 'nested', (('safe.bin', 3),), read)
            self.assertEqual(list((target/'nested').iterdir()), [])
            self.assertEqual(list(target.iterdir()), [target/'nested'])
