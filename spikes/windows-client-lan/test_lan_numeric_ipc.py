"""Verify real inherited child pipes and bounded shutdown; no network."""
import asyncio
from pathlib import Path
import os
import sys
import tempfile
import unittest


class BrokerPipeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='rtc9-ipc-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(scratch.cleanup)
        self.script = Path(scratch.name) / 'synthetic_child.py'
        self.script.write_text('''import json, sys, time
for line in sys.stdin:
    recv = json.loads(line)
    if recv['op'] == 'quit':
        break
    if recv['op'] == 'hang':
        print(json.dumps({'event': 'waiting'}), flush=True)
        time.sleep(10)
    elif recv['op'] == 'invalid':
        print('invalid receipt', flush=True)
    else:
        print(json.dumps({'event': recv['op'], 'size': len(recv['secret'])}), flush=True)
''', encoding='ascii')

    async def launch(self):
        from lan_numeric_ipc import BrokerPipe
        child = await BrokerPipe.start(sys.executable, '-B', str(self.script))
        self.addAsyncCleanup(child.close)
        return child

    async def test_private_commands_use_only_the_inherited_pipe_and_quit_reaps_child(self):
        child = await self.launch()
        await child.send('fixture', secret='pipe-only')
        self.assertEqual(await child.receive(), {'event': 'fixture', 'size': 9})
        await child.close()
        self.assertEqual(child.process.returncode, 0)

    async def test_bad_receipt_is_rejected_not_forwarded_as_an_event(self):
        child = await self.launch()
        await child.send('invalid')
        with self.assertRaisesRegex(ConnectionError, 'broker receipt'):
            await child.receive()

    async def test_nonresponsive_broker_is_reaped_even_if_quit_is_ignored(self):
        child = await self.launch()
        await child.send('hang')
        self.assertEqual(await child.receive(), {'event': 'waiting'})
        async with asyncio.timeout(5):
            await child.close()
        self.assertIsNotNone(child.process.returncode)
        self.assertNotEqual(child.process.returncode, 0)
