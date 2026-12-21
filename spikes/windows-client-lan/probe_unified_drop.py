"""Trace a fixture drop through both shipped LAN backends and the real Shell resolver.

Run via check_unified_local_console on the logged-in desktop, during the temporary
Explorer check. No desktop capture, clipboard, or pointer input is needed.
"""
import asyncio
import os
from pathlib import Path

from probe_tls_engine import cleanup
from test_lan_backend import Lan


GUARD = '''\
import os
import sys
from pathlib import Path
root = Path(__file__).resolve().parent
sys.path[:0] = [str(root), str(root / 'features'), str(root / 'engine/tools')]
import lan_backend
import rtc_drop_session
original = rtc_drop_session.resolve_on_host
expected = Path(os.environ['RTC_TEST_DROP_DEST'])
async def allowed(helper, point):
    actual = await original(helper, point)
    return actual if actual == expected else None
rtc_drop_session.resolve_on_host = allowed
lan_backend.main()
'''


async def check(bundle, geometry, dest, fixture):
    mailbox = fixture / 'lan-drop-mailbox'
    mailbox.mkdir()
    source = fixture / 'lan-drop-source.bin'
    payload = bytes(range(251)) * 3001
    source.write_bytes(payload)
    published = dest / source.name
    assert not published.exists()
    guarded = bundle / 'probe_drop_host.py'
    guarded.write_text(GUARD, encoding='ascii')
    event = bundle / 'viewer/event.exe'
    local, remote = '310000001', '310000002'
    marker = mailbox / 'ready'

    async def wait(predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(.025)

    class BundledPair(Lan):
        def config(self, *args, **kwargs):
            return dict(super().config(*args, **kwargs), clipboard=False, audio=False, drop=True)

        async def launch(self, config):
            self.entry = guarded if config['device_code'] == remote else bundle / 'lan_backend.py'
            return await super().launch(config)

    try:
        BundledPair.setUpClass()
        case = BundledPair()
        case.environment = dict(os.environ, RTC_LAN_DROP_MAILBOX=str(mailbox), RTC_TEST_DROP_DEST=str(dest))
        case.python = bundle / 'runtime/python.exe'
        try:
            await case.asyncSetUp()  # Test-only echoes for channels unrelated to drag and drop.
            host, controller, _ = await case.pair()
            await case.enable(host)
            await case.send(controller, f'CONNECT {remote} -')
            await case.expect(host, f'REQUEST {local}')
            assert not marker.exists(), 'mailbox opened without authorization'
            await case.send(host, 'ACCEPT')
            await case.expect(host, 'HOST')
            await case.expect(controller, 'VIEW ')
            await wait(marker.is_file)
            producer = await asyncio.create_subprocess_exec(
                str(event), *map(str, (*geometry, 'child', source)),
                env=dict(os.environ, RTC_DROP_MAILBOX=str(mailbox)))
            try:
                assert await asyncio.wait_for(producer.wait(), 8) == 0, 'native drop fixture failed'
            finally:
                if producer.returncode is None:
                    producer.kill()
                    await producer.wait()
            await wait(published.is_file)
            assert published.read_bytes() == source.read_bytes() == payload
            assert not (dest.parent / source.name).exists()
            await case.send(controller, 'END')
            await case.expect(controller, 'CLOSED')
            await case.expect(host, 'CLOSED')
            await wait(lambda: not any(mailbox.iterdir()))
        finally:
            await cleanup(case)
    finally:
        BundledPair.doClassCleanups()
        published.unlink(missing_ok=True)
        source.unlink(missing_ok=True)
        guarded.unlink(missing_ok=True)
    print('UNIFIED_TLS_EXPLORER_DROP_PASS', f'bytes={len(payload)}', 'mailbox_revoked=1', flush=True)
