import asyncio
import sys
import unittest

from clipboard_session import supervise


class ViewerLife(unittest.IsolatedAsyncioTestCase):
    async def test_session_ends_when_viewer_exits(self):
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def clipboard():
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        async def viewer():
            await started.wait()
            return 23

        self.assertEqual(await asyncio.wait_for(supervise(viewer(), clipboard()), 1), 23)
        self.assertTrue(stopped.is_set())

    async def test_clipboard_failure_does_not_close_viewer(self):
        async def unavailable():
            raise OSError('offline')

        async def viewer():
            await asyncio.sleep(0.02)
            return 31

        self.assertEqual(await supervise(viewer(), unavailable()), 31)

    async def test_real_child_process_exit_stops_sync(self):
        child = await asyncio.create_subprocess_exec(sys.executable, '-c', 'import time; time.sleep(.2)')
        cancelled = asyncio.Event()

        async def sync():
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.assertEqual(await asyncio.wait_for(supervise(child.wait(), sync()), 3), 0)
        self.assertTrue(cancelled.is_set())
