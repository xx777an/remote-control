import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import rtc_audio
from rtc_audio import until_disconnect

class AudioLifetime(unittest.IsolatedAsyncioTestCase):
    async def test_each_live_window_gets_its_own_sink_and_removal_does_not_stop_main(self):
        with tempfile.TemporaryDirectory() as td:
            main = Path(td) / 'volume'
            flag = main.with_name('volume.window-123.live')
            orphan = main.with_name('volume.window-456')
            orphan.write_bytes(b'0 100')  # Old settings alone must not start another sink.
            second = flag.with_suffix('')
            source = asyncio.StreamReader()
            observed = asyncio.Queue()

            async def play(queue, path, default):
                observed.put_nowait(('start', path, default))
                try:
                    while True:
                        observed.put_nowait(('pcm', path, await queue.get()))
                finally:
                    observed.put_nowait(('stop', path, None))

            async def event():
                return await asyncio.wait_for(observed.get(), 2)

            async with asyncio.TaskGroup() as jobs:
                route = jobs.create_task(rtc_audio.route_windows(source, main, play))
                self.assertEqual(await event(), ('start', main, (False, 100)))
                flag.touch()
                self.assertEqual(await event(), ('start', second, (True, 100)))
                block = bytes((1, 0, 2, 0)) * 480
                source.feed_data(block)
                self.assertEqual({await event(), await event()}, {('pcm', main, block), ('pcm', second, block)})
                flag.unlink()
                self.assertEqual(await event(), ('stop', second, None))
                source.feed_data(block)
                self.assertEqual(await event(), ('pcm', main, block))
                source.feed_eof()
                self.assertEqual(await event(), ('stop', main, None))
            self.assertIsNone(route.result())

    async def test_disconnect_cancels_audio(self):
        rd = asyncio.StreamReader()
        started = asyncio.Event()
        stopped = asyncio.Event()
        async def audio():
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()
        task = asyncio.create_task(until_disconnect(rd, audio()))
        await started.wait()
        rd.feed_eof()
        await asyncio.wait_for(task, 1)
        self.assertTrue(stopped.is_set())

    async def test_cancel_during_spawn_reaps_real_child(self):
        spawned = asyncio.Event()
        release = asyncio.Event()
        original = asyncio.create_subprocess_exec
        children = []

        async def delayed(*args, **kw):
            child = await original(*args, **kw)
            children.append(child)
            spawned.set()
            await release.wait()
            return child

        try:
            with patch.object(asyncio, 'create_subprocess_exec', delayed):
                task = asyncio.create_task(rtc_audio.spawn(sys.executable, '-c', 'import time; time.sleep(15)'))
                await asyncio.wait_for(spawned.wait(), 3)
                task.cancel()
                await asyncio.sleep(0)
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 3)
                self.assertIsNotNone(children[0].returncode)
        finally:
            for child in children:
                await rtc_audio.stop(child)
