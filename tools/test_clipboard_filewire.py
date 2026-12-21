import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import clipboard_filewire as wire


class WireTests(unittest.TestCase):
    def test_offer_round_trip(self):
        message = ('offer', 2**64 - 1, (('图像 🚀.png', 0), ('large.bin', 2**31)))
        body = wire.encode(message)
        self.assertEqual(body[:2], bytes([255, 70]))
        self.assertEqual(wire.decode(body), message)
        self.assertEqual(wire.decode(wire.encode(('offer', 1, []))), ('offer', 1, ()))

    def test_range_messages_round_trip(self):
        for message in (('read', 1, 31, 2**31 - wire.CHUNK, wire.CHUNK),
                        ('read', 1, 0, 2**31, 0),
                        ('data', 2, 31, 10, bytes(range(256)) * 1024),
                        ('data', 2, 0, 0, b'')):
            with self.subTest(kind=message[0], index=message[2]):
                body = wire.encode(message)
                self.assertLessEqual(len(body), wire.MAX_BODY)
                self.assertEqual(wire.decode(body), message)

    def test_encoder_rejects_invalid_fields(self):
        for message in (('offer', 0, ()), ('offer', True, ()), ('offer', 2**64, ()),
                        ('offer', 1, (('a', 2**31 + 1),)),
                        ('offer', 1, (('a', True),)),
                        ('offer', 1, tuple((str(i), 0) for i in range(33))),
                        ('offer', 1, (('A.txt', 0), ('a.TXT', 0))),
                        ('read', 1, -1, 0, 1), ('read', 1, 32, 0, 1),
                        ('read', 1, 0, -1, 1), ('read', 1, 0, 2**31, 1),
                        ('read', 1, 0, 0, wire.CHUNK + 1),
                        ('data', 1, 0, 2**31, b'x'),
                        ('data', 1, 0, 0, bytes(wire.CHUNK + 1)),
                        ('data', 1, 0, 0, 'not bytes'), ('unknown', 1)):
            with self.subTest(kind=message[0]), self.assertRaises(ValueError):
                wire.encode(message)

    def test_unsafe_names_rejected(self):
        for name in ('', '.', '..', 'a/b', 'a' + chr(92) + 'b', 'a:b', 'a?.txt',
                     'a ', 'a.', 'a' + chr(0), 'a' + chr(127), 'a' + chr(133),
                     'nul.txt', 'LPT¹.log', 'Con .txt', 'COM1.more.txt',
                     'x' * 256, chr(0xD800)):
            with self.subTest(name=repr(name)), self.assertRaises(ValueError):
                wire.encode(('offer', 1, ((name, 0),)))

    def test_decoder_rejects_malformed_bodies(self):
        offer = wire.encode(('offer', 1, (('z', 0),)))
        read = wire.encode(('read', 1, 0, 0, 1))
        data = wire.encode(('data', 1, 0, 0, bytes(wire.CHUNK)))
        bad_name = offer.replace(b'z', bytes([255]))
        for body in (*[offer[:i] for i in range(len(offer))], read[:-1], offer + b'x',
                     read + b'x', data + b'x', bytes(wire.MAX_BODY + 1),
                     b'NO' + offer[2:], offer[:2] + bytes([255]) + offer[3:], bad_name,
                     read[:-4] + struct.pack('!I', wire.CHUNK + 1)):
            with self.subTest(size=len(body), prefix=body[:16]), self.assertRaises(ValueError):
                wire.decode(body)


@unittest.skipUnless(os.name == 'nt', 'Win32 source')
class FileOfferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def file(self, name, data=b'abcde'):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_metadata_only_then_bounded_reads(self):
        path = self.file('资料.txt', b'abcdef')
        empty = self.file('empty.txt', b'')
        open_selected = wire._open_selected
        streams = []

        class NoEarlyRead:
            def __init__(self, stream):
                self.stream = stream
                self.allowed = False

            def __getattr__(self, name):
                if name in ('read', 'readinto', 'readall') and not self.allowed:
                    raise AssertionError('file content accessed during offer')
                return getattr(self.stream, name)

        def instrument(path):
            stream = NoEarlyRead(open_selected(path))
            streams.append(stream)
            return stream

        with patch.object(wire, '_open_selected', side_effect=instrument):
            offer = wire.FileOffer([path, empty])
        self.addCleanup(offer.close)
        self.assertEqual(offer.entries, (('资料.txt', 6), ('empty.txt', 0)))
        for stream in streams:
            self.assertEqual(stream.tell(), 0)
            stream.allowed = True
        self.assertEqual(offer.read(0, 2, 3), b'cde')
        self.assertEqual(offer.read(0, 0, 2), b'ab')
        self.assertEqual(offer.read(1, 0, 0), b'')

    def test_open_handle_is_used_after_rename(self):
        selected = self.file('chosen.txt', b'original')
        offer = wire.FileOffer([selected])
        self.addCleanup(offer.close)
        selected.rename(self.root / 'moved.txt')
        self.file('chosen.txt', b'other!!!')
        self.assertEqual(offer.read(0, 0, 8), b'original')

    def test_range_and_close(self):
        path = self.file('big.bin', b'x' * (wire.CHUNK + 3))
        offer = wire.FileOffer([path])
        self.addCleanup(offer.close)
        self.assertEqual(offer.read(0, 3, wire.CHUNK), b'x' * wire.CHUNK)
        for args in ((1, 0, 1), (-1, 0, 1), (True, 0, 1), (0, -1, 1),
                     (0, wire.CHUNK, 4), (0, wire.CHUNK + 4, 0),
                     (0, 0, -1), (0, 0, wire.CHUNK + 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                offer.read(*args)
        offer.close()
        offer.close()
        with self.assertRaises(ValueError):
            offer.read(0, 0, 1)
        path.unlink()

    def test_rejects_nonlocal_nonregular_and_invalid_selection(self):
        path = self.file('good.txt')
        sep = chr(92)
        unc = sep * 2 + sep.join(('unused', 'share', 'file.txt'))
        for paths in ([self.root], [Path('good.txt')], [unc], [str(path) + ':stream'],
                      [self.root / 'missing.txt'], [path, path], [path] * 33):
            with self.subTest(paths=paths), self.assertRaises((OSError, ValueError)):
                wire.FileOffer(paths)

    def test_rejects_reparse_leaf_and_parent(self):
        target = self.file('target.txt')
        link = self.root / 'link.txt'
        junction = self.root / 'junction'
        result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J',
                                 str(junction), str(self.root)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(junction.rmdir)
        with self.assertRaises((OSError, ValueError)):
            wire.FileOffer([junction / target.name])
        try:
            link.symlink_to(target)
        except OSError as exc:
            self.skipTest(f'Creating a file symlink is unavailable: {exc}')
        with self.assertRaises((OSError, ValueError)):
            wire.FileOffer([link])

    def test_partial_failure_releases_open_files(self):
        path = self.file('first.txt')
        with self.assertRaises((OSError, ValueError)):
            wire.FileOffer([path, self.root / 'missing.txt'])
        # Read-only offer handles deny writers while open.
        with path.open('ab') as stream:
            stream.write(b'!')

