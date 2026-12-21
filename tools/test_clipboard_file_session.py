import asyncio
from concurrent.futures import Future
import struct
import unittest
from unittest.mock import patch

import clipboard_file_session as files
import clipboard_text as clip


class FileFrames(unittest.IsolatedAsyncioTestCase):
    async def test_files_are_separate_from_text_and_images(self):
        prefix = bytes([255, 70])
        body = prefix + b'file metadata'
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack('!I', len(body)) + body + clip.frame('中文'))
        self.assertEqual(await clip.read_frame(reader, images=True, file_decoder=(prefix, 100, lambda b: (b,))), (body,))
        self.assertEqual(await clip.read_frame(reader, images=True), '中文')

    async def test_file_limit_rejected_before_reading_missing_body(self):
        prefix = bytes([255, 70])
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack('!I', 200) + prefix)
        reader.feed_eof()
        with self.assertRaises(clip.InvalidFrame):
            await clip.read_frame(reader, images=True, file_decoder=(prefix, 100, lambda b: b))

    async def test_old_version_rejects_file_message(self):
        reader = asyncio.StreamReader()
        reader.feed_data(struct.pack('!I', 3) + bytes([255, 70, 0]))
        with self.assertRaises(clip.InvalidFrame):
            await clip.read_frame(reader, images=True)


class LeaseTeardown(unittest.IsolatedAsyncioTestCase):
    async def test_revoke_during_eof_cleanup_waits_for_sta_and_source(self):
        trace = []
        receiving, eof = asyncio.Event(), asyncio.Event()
        joining, release = asyncio.Event(), asyncio.Event()
        reader = asyncio.StreamReader()
        reader.feed_data(clip.FILE_HELLO)

        class Writer:
            def write(self, data):
                pass

            async def drain(self):
                pass

            def close(self):
                trace.append('writer closed')

            async def wait_closed(self):
                trace.append('writer drained')

        class Channel:
            def __init__(self, *args, **kwargs):
                self.source = self

            read_remote = None

            async def receive(self):
                receiving.set()
                await eof.wait()
                raise asyncio.IncompleteReadError(b'', 1)

            async def idle(self, *args):
                await asyncio.Future()

            serve = heartbeat = poll = apply = idle

            def stop(self):
                trace.append('reads disabled')

            def close(self):
                trace.append('source closed')

        class STA:
            def __init__(self, *args):
                self.ready = Future()
                self.ready.set_result(None)

            async def close(self):
                joining.set()
                await release.wait()
                trace.append('STA and wake event closed')

        with patch.object(files, 'FileChannel', Channel), patch.object(files, 'ClipboardSTA', STA):
            task = asyncio.create_task(files.exchange_broker_stream(reader, Writer(), authorized=lambda: True))
            try:
                await asyncio.wait_for(receiving.wait(), 2)
                eof.set()
                await asyncio.wait_for(joining.wait(), 2)
                for _ in range(2):
                    self.assertTrue(task.cancel())
                    await asyncio.sleep(0)  # deliver cancellation with STA cleanup still blocked
                self.assertEqual(trace, ['reads disabled'])
                self.assertFalse(task.done())
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 2)
        self.assertEqual(trace, ['reads disabled', 'STA and wake event closed', 'source closed',
                                 'writer closed', 'writer drained'])
