"""Exercise the foreground QA guard with native staging, no desktop/input."""
from contextlib import closing
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from forward_drop_qa_host import PAYLOAD_SIZE, fixture_name, receiver_guard

TOOLS = Path(__file__).resolve().parents[2] / 'tools'


@unittest.skipUnless(sys.platform == 'win32', 'native staging needs Windows')
class ForwardDropGuard(unittest.IsolatedAsyncioTestCase):
    async def test_exact_target_and_name_allow_native_copy_without_overwrite(self):
        tools = str(TOOLS)
        sys.path.insert(0, tools)
        self.addCleanup(sys.path.remove, tools)
        import rtc_drop_session as session

        with tempfile.TemporaryDirectory(prefix='drop-guard-', dir=os.environ['TMPDIR']) as work:
            root = Path(work)
            intended = root / 'intended'
            nearby = root / 'nearby'
            intended.mkdir()
            nearby.mkdir()
            match = (0, 640, 480, 320, 240)
            miss = (0, 640, 480, 330, 240)

            async def controlled_shell(_helper, point):
                return intended if point == match else nearby

            fixture = bytes(range(251)) * 3001
            name = fixture_name('lan-acde1234')
            self.assertEqual(len(fixture), PAYLOAD_SIZE)
            entries = ((name, PAYLOAD_SIZE),)
            published = intended / name
            notes = []
            original_stage = session.drop.StagedDrop
            with patch.object(session, 'resolve_on_host', controlled_shell):
                with receiver_guard(session, intended, name, notes.append):
                    self.assertIsNone(await session.resolve_on_host(None, miss))
                    self.assertEqual(await session.resolve_on_host(None, match), intended)
                    for directory, offer in ((nearby, entries), (intended, ((name, PAYLOAD_SIZE - 1),)),
                                             (intended, (('other.bin', PAYLOAD_SIZE),))):
                        with self.assertRaises(ValueError):
                            session.drop.StagedDrop(directory, offer)
                    with closing(session.drop.StagedDrop(intended, entries)) as batch:
                        while batch.cursor:
                            index, offset, size = batch.cursor
                            self.assertEqual(index, 0)
                            batch.append(fixture[offset:offset + size])
                        batch.publish()
                    self.assertEqual(published.read_bytes(), fixture)
                    with self.assertRaises(FileExistsError):
                        session.drop.StagedDrop(intended, entries)
                    self.assertEqual(published.read_bytes(), fixture)
                    self.assertEqual(list(intended.iterdir()), [published])
                    self.assertEqual(list(nearby.iterdir()), [])
            self.assertIs(session.drop.StagedDrop, original_stage)
            self.assertEqual(notes, ['ARMED', 'DENY_RESOLVER', 'MATCH_RESOLVER'] + ['DENY_BATCH'] * 3)
