"""Windows engine lifecycle: real job, processes and private sockets; no input injection."""
import asyncio
import os
from pathlib import Path
import socket
import sys
import tempfile
import textwrap
import unittest

from lan_engine import EngineError, ManagedEngine

FIXTURE = '''
import argparse, os, socket, subprocess, sys, time
from pathlib import Path
p = argparse.ArgumentParser()
for flag in ('host', 'port', 'cursor-port', 'cursor-default', 'trial-ready-file', 'fps'):
    p.add_argument('--' + flag)
a, _ = p.parse_known_args()
host = a.host
assert host == '127.0.0.1' and os.environ['S32_CURSOR_LOOPBACK'] == '1'
assert 'S32_FIXTURE_POISON' not in os.environ
if a.cursor_port:
    (Path(__file__).resolve().parent.parent / 'fps-fixture').write_text(str(a.fps), encoding='ascii')
    (Path(__file__).resolve().parent.parent / 'cursor-default-fixture').write_text(str(a.cursor_default), encoding='ascii')
    script = "import socket, sys, time; s=socket.socket(); s.bind(('127.0.0.1',int(sys.argv[1]))); s.listen(); time.sleep(120)"
    subprocess.Popen([sys.executable, '-I', '-c', script, a.cursor_port])
s = socket.socket()
s.bind((host, int(a.port)))
s.listen()
if a.trial_ready_file:
    Path(a.trial_ready_file).write_text(str(s.getsockname()[1]), encoding="ascii")
time.sleep(120)
'''


@unittest.skipUnless(sys.platform == 'win32', 'Windows job objects required')
class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = self.root / 'tools'
        self.tools.mkdir()
        for name in ('native_stream.py', 'input_server.py', 'warm_route.py',
                     'warm_cursor.py', 'capture_pool.py', 'warm_input.py', 'codec_fallback.py'):
            (self.tools / name).write_text(textwrap.dedent(FIXTURE), encoding='ascii')
        self.engine = ManagedEngine(self.tools, Path(sys._base_executable), scratch_dir=self.root)
        self.addCleanup(self.engine.close)

    async def test_input_crash_recovers_without_restarting_video_or_reusing_dead_endpoint(self):
        ports = await self.engine.start()
        capture, keys = self.engine.workers
        keys.kill(); keys.wait(timeout=2)
        self.assertFalse(self.engine.healthy())
        replacement = await self.engine.recover_input()
        self.assertIsNotNone(replacement, 'input worker failure must not terminate an otherwise live session')
        self.assertNotEqual(replacement, ports[1])
        self.assertIs(self.engine.workers[0], capture)
        self.assertTrue(self.engine.healthy())
        for port in (ports[0], replacement, ports[2]):
            with socket.create_connection(('127.0.0.1', port), timeout=.5): pass
        self.engine.close()
        self.assertIsNone(await self.engine.recover_input())

    async def test_video_worker_receives_lan_fps_target(self):
        await self.engine.start()
        self.assertEqual((self.engine.workspace / 'fps-fixture').read_text(), '144')

    async def test_initial_capture_output_is_available_to_input_worker(self):
        await self.engine.start()
        path = self.engine.workspace / 'output'
        self.assertTrue(path.is_file(), 'input drops all events when capture output is not published')
        self.assertEqual(path.read_text(encoding='ascii'), '0')

    async def test_managed_cursor_sends_real_bitmap_even_for_windows_default_arrow(self):
        await self.engine.start()
        setting = (self.engine.workspace / 'cursor-default-fixture').read_text(encoding='ascii')
        self.assertEqual(setting, '0', 'the DEFAULT shortcut drops the host arrow bitmap needed by F8')

    async def test_start_listens_and_close_removes_tree_and_workspace(self):
        os.environ['S32_FIXTURE_POISON'] = '1'
        self.addCleanup(os.environ.pop, 'S32_FIXTURE_POISON')
        ports = await self.engine.start()
        self.assertEqual(len(set(ports)), 3)
        for port in ports:
            with socket.create_connection(('127.0.0.1', port), timeout=.5):
                pass
        workspace = self.engine.workspace
        self.engine.close()
        self.engine.close()
        self.assertFalse(workspace.exists())
        for port in ports:
            with self.assertRaises(OSError):
                socket.create_connection(('127.0.0.1', port), timeout=.5)


if __name__ == '__main__':
    unittest.main()
