import tempfile
import unittest
from pathlib import Path

from file_transfer import Sender, Receiver, offer


class FileTransferTests(unittest.TestCase):
    def test_transfer_reports_progress_and_lands_byte_exact(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'a.bin'
            source.write_bytes(bytes(range(256)) * 400)
            receiver = Receiver(root / 'rx')
            session = offer(source)
            self.assertEqual(receiver.accept(session), 'accepted')
            sender = Sender(source, session)
            try:
                while not sender.done:
                    sender.pump(receiver, chunk=65536)
            finally:
                sender.close()
            self.assertTrue(receiver.finish())
            self.assertEqual((root / 'rx' / 'a.bin').read_bytes(), source.read_bytes())
            kinds = [event[0] for event in receiver.events]
            self.assertEqual(kinds[0], 'accepted')
            self.assertEqual(kinds[-1], 'complete')
            self.assertIn('progress', kinds)
            self.assertTrue(all(0 < value <= 1 for _, value in receiver.events[1:-1]))

    def test_cancel_mid_transfer_leaves_no_file_or_partial(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'b.bin'
            source.write_bytes(b'x' * 1000)
            receiver = Receiver(root / 'rx')
            session = offer(source)
            receiver.accept(session)
            sender = Sender(source, session)
            try:
                sender.pump(receiver, chunk=100)
                receiver.cancel()
                sender.pump(receiver, chunk=100)
            finally:
                sender.close()
            self.assertFalse((root / 'rx' / 'b.bin').exists())
            self.assertEqual(list((root / 'rx').glob('*.part')), [])
            self.assertEqual(receiver.events[-1][0], 'cancelled')
            self.assertFalse(receiver.finish())

    def test_existing_name_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'c.txt'
            source.write_text('new')
            target = root / 'rx'
            target.mkdir()
            (target / 'c.txt').write_text('old')
            self.assertEqual(Receiver(target).accept(offer(source)), 'conflict')
            self.assertEqual((target / 'c.txt').read_text(), 'old')
            renamed = Receiver(target)
            self.assertEqual(renamed.accept(offer(source), rename=True), 'accepted')
            self.assertEqual(renamed.path.name, 'c (1).txt')

    def test_tampered_size_never_lands(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'd.bin'
            source.write_bytes(b'y' * 300)
            session = dict(offer(source), size=299)
            receiver = Receiver(root / 'rx')
            self.assertEqual(receiver.accept(session), 'accepted')
            sender = Sender(source, session)
            try:
                while not sender.done:
                    sender.pump(receiver, chunk=64)
            finally:
                sender.close()
            self.assertFalse(receiver.finish())
            self.assertEqual(receiver.events[-1][0], 'corrupt')
            self.assertFalse((root / 'rx' / 'd.bin').exists())
            self.assertEqual(list((root / 'rx').glob('*.part')), [])

    def test_unsafe_names_and_bad_fields_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'e.txt'
            source.write_text('data')
            good = offer(source)
            for name in ('../evil.bin', 'C:/evil.bin', 'a\x00.bin', '', '.', '..', 'a/b'):
                self.assertEqual(Receiver(root / 'rx').accept(dict(good, name=name)), 'rejected', name)
            for field, value in (('size', -1), ('size', '3'), ('sha256', 'zz'), ('id', '../x')):
                self.assertEqual(Receiver(root / 'rx').accept(dict(good, **{field: value})), 'rejected', field)
            self.assertFalse((root / 'rx').exists())
