import asyncio
import os
from pathlib import Path
import tempfile
import unittest

from receipt import DropTarget
from rtc_drop_reverse import receive_release


class ReleaseReceipt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        self.tmp = tempfile.TemporaryDirectory(prefix='reverse-target-', dir=scratch)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / 'shown'
        self.folder.mkdir()
        self.other = self.root / 'other'
        self.other.mkdir()
        self.mailbox = self.root / 'mailbox'
        self.mailbox.mkdir()
        self.ticks = [100]
        self.target = DropTarget(lambda: self.ticks[0])
        self.addCleanup(self.target.close)

    def arm(self):
        return self.target.arm(13, 51, (-60, -20, 20, 30), self.folder)

    def test_wrong_window_gesture_and_outside_point_cannot_redeem(self):
        ticket = self.arm()
        self.assertIsNone(self.target.release(ticket, 13, 52, -10, 0))
        self.assertIsNone(self.target.release(ticket, 14, 51, -10, 0))
        self.assertIsNone(self.target.release(ticket, 13, 51, 20, 0))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_hidden_or_expired_candidate_is_never_accepted(self):
        ticket = self.arm()
        self.assertIsNone(self.target.release(ticket, 13, 51, -10, 0))
        ticket = self.arm()
        self.assertTrue(self.target.shown(ticket))
        self.ticks[0] += 1000
        self.assertIsNone(self.target.release(ticket, 13, 51, -10, 0))

    async def test_visible_receipt_pins_exact_destination_until_copy_finishes(self):
        ticket = self.arm()
        self.assertTrue(self.target.shown(ticket))
        lease = self.target.release(ticket, 13, 51, -10, 0)
        self.assertIsNotNone(lease)
        self.assertIsNone(self.target.release(ticket, 13, 51, -10, 0))
        data = b'the file goes to the named folder'

        async def read(index, offset, count):
            with self.assertRaises(OSError):
                self.folder.rename(self.root / 'replacement')
            return data[offset:offset+count]

        async def grant():
            return True

        with lease:
            await receive_release(self.mailbox, lease.destination, [('copy.txt', len(data))],
                                  read, lambda: lease.active, grant, lambda: lease.active)
        self.assertEqual((self.folder/'copy.txt').read_bytes(), data)
        self.assertEqual(list(self.other.iterdir()), [])
        self.folder.rename(self.root / 'renamed-after-finish')

    async def test_denied_commit_leaves_no_file_or_staging(self):
        ticket = self.arm()
        self.assertTrue(self.target.shown(ticket))
        lease = self.target.release(ticket, 13, 51, -10, 0)

        async def no_data(*args):
            self.fail('empty file must not read body')

        async def deny():
            return False

        with lease, self.assertRaisesRegex(ValueError, 'not authorized'):
            await receive_release(self.mailbox, lease.destination, [('empty.txt', 0)],
                                  no_data, lambda: lease.active, deny, lambda: lease.active)
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertCountEqual([p.name for p in self.root.iterdir()], ['shown', 'other', 'mailbox'])

    def test_rearm_invalidates_old_ticket_even_when_window_and_point_match(self):
        first = self.arm()
        self.assertTrue(self.target.shown(first))
        second = self.target.arm(13, 51, (-60, -20, 20, 30), self.other)
        self.assertIsNone(self.target.release(first, 13, 51, -10, 0))
        self.assertTrue(self.target.shown(second))
        with self.target.release(second, 13, 51, -10, 0) as lease:
            self.assertEqual(lease.destination, self.other)

    async def test_existing_name_rejects_before_body_or_commit(self):
        existing = self.folder / 'same.txt'
        existing.write_bytes(b'keep original')
        ticket = self.arm()
        self.assertTrue(self.target.shown(ticket))

        async def unexpected(*args):
            self.fail('a name conflict must not read body or request commit')

        with self.target.release(ticket, 13, 51, -10, 0) as lease:
            with self.assertRaises(FileExistsError):
                await receive_release(self.mailbox, lease.destination, [('same.txt', 4)],
                                      unexpected, lambda: lease.active, unexpected, lambda: lease.active)
        self.assertEqual(existing.read_bytes(), b'keep original')
        self.assertEqual(list(self.folder.iterdir()), [existing])


if __name__ == '__main__':
    unittest.main(verbosity=2)