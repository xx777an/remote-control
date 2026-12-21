"""Authorized xj-f <-> 147 file transfer over a real WebRTC data channel (synthetic bytes only)."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
from urllib.parse import urlencode

import aiohttp

from device_proof_tls import serve_proof_fixture
from signal_server import create_app

HERE = Path(__file__).resolve().parent
EDGE = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
SSH = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5',
       '-o', 'ExitOnForwardFailure=yes', '-o', 'ForwardAgent=no', '-i', str(Path.home() / '.ssh' / 'id_ed25519_147')]
TARGET = 'Administrator@192.168.6.3'
REMOTE_PROFILE = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rc-edge-file'
REMOTE_EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'


class Tab:
    def __init__(self, session, ws):
        self.session = session
        self.ws = ws
        self.seq = 0

    @classmethod
    async def open(cls, port, url, *, deadline=30):
        async with aiohttp.ClientSession(trust_env=False) as probe:
            for _ in range(int(deadline * 4)):
                try:
                    async with probe.get(f'http://127.0.0.1:{port}/json/list') as response:
                        targets = await response.json()
                except aiohttp.ClientError:
                    targets = []
                page = next((t for t in targets if t.get('type') == 'page' and t.get('webSocketDebuggerUrl')), None)
                if page:
                    break
                await asyncio.sleep(0.25)
            else:
                raise TimeoutError('devtools page not available')
        session = aiohttp.ClientSession(trust_env=False)
        ws = await session.ws_connect(page['webSocketDebuggerUrl'], max_msg_size=0)
        tab = cls(session, ws)
        await tab.call('Page.navigate', {'url': url})
        return tab

    async def call(self, method, params=None):
        self.seq += 1
        await self.ws.send_json({'id': self.seq, 'method': method, 'params': params or {}})
        while True:
            message = json.loads(await asyncio.wait_for(self.ws.receive_str(), 20))
            if message.get('id') == self.seq:
                return message.get('result', {})

    async def js(self, expression):
        result = await self.call('Runtime.evaluate',
                                 {'expression': expression, 'returnByValue': True, 'awaitPromise': True})
        return (result.get('result') or {}).get('value')

    async def close(self):
        await self.ws.close()
        await self.session.close()


async def wait_for(predicate, timeout=25, interval=0.25):
    for _ in range(int(timeout / interval)):
        value = await predicate()
        if value:
            return value
        await asyncio.sleep(interval)
    raise TimeoutError('condition not met')


async def run(root):
    host_ticket, viewer_ticket = (secrets.token_urlsafe(24) for _ in range(2))
    sys.path.insert(0, str(HERE.parent / '004-desktop'))
    from device_grants import DeviceGrants
    from uuid import uuid4
    grants = DeviceGrants(root / 'grants.sqlite')
    peer = uuid4()
    grants.grant(peer, control=True)
    lease = grants.open(peer, 'control')
    app = create_app(host_ticket, viewer_ticket=viewer_ticket, viewer_control=True,
                     viewer_allowed=lambda: grants.current(lease), require_tls=True)
    signal_port = None
    tunnel = None
    host_tab = viewer_tab = None
    try:
        async with serve_proof_fixture(app, root / 'signal') as (url, ca):
            signal_port = url.port
            tunnel = await asyncio.create_subprocess_exec(
                *SSH, '-N',
                '-R', f'127.0.0.1:{signal_port}:127.0.0.1:{signal_port}',
                '-L', '127.0.0.1:9223:127.0.0.1:9223',
                TARGET, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            await asyncio.sleep(2)
            assert tunnel.returncode is None, 'tunnel closed: ' + (await tunnel.stderr.read()).decode()[:200]
            remote = await asyncio.create_subprocess_exec(
                *[a for a in SSH], TARGET,
                f'"{REMOTE_EDGE}" --headless=new --ignore-certificate-errors --remote-debugging-port=9223 '
                f'--user-data-dir={REMOTE_PROFILE} --no-first-run --no-default-browser-check about:blank',
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            base = str(url).rstrip('/') + '/?' + urlencode({'demo': 'canvas', 'fileFixture': '1'})
            host_url = base + f'#host:{host_ticket}'
            viewer_url = base + f'#viewer:{viewer_ticket}'
            profile = root / 'edge-host'
            host_proc = await asyncio.create_subprocess_exec(
                str(EDGE), '--headless=new', '--ignore-certificate-errors', '--remote-debugging-port=9222', f'--user-data-dir={profile}',
                '--no-first-run', '--no-default-browser-check', 'about:blank',
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            try:
                host_tab = await Tab.open(9222, host_url)
                viewer_tab = await Tab.open(9223, viewer_url)

                async def ready():
                    for tab in (host_tab, viewer_tab):
                        if not await tab.js("document.querySelector('#send')?.disabled === false"):
                            return False
                    return await host_tab.js("document.querySelector('#log').textContent.includes('ICE:')")

                try:
                    await wait_for(ready, timeout=30)
                except TimeoutError:
                    for label, tab in (('host', host_tab), ('viewer', viewer_tab)):
                        print(label, 'URL', await tab.js('location.href'), flush=True)
                        print(label, 'LOG', (await tab.js("document.querySelector('#log')?.textContent")) or '', flush=True)
                        print(label, 'STATE', await tab.js("({send: !!document.querySelector('#send'), disabled: document.querySelector('#send')?.disabled, ws: typeof ws !== 'undefined' ? ws.readyState : null, pc: typeof pc !== 'undefined' ? !!pc : null})"), flush=True)
                    raise
                for tab in (host_tab, viewer_tab):
                    await tab.js("document.querySelector('#send').click()")
                for tab in (host_tab, viewer_tab):
                    assert await tab.js("Boolean(window.fileApi) && fileApi.enable()"), 'file panel missing or gated'
                await wait_for(lambda: host_tab.js("fileApi.state().local && fileApi.state().remote"))
                print('DUAL_FILE_GATE_OPEN both sides opted in', flush=True)

                await viewer_tab.js("fileApi.send('147-到-xjf-8MiB.bin', 8388608)")
                await wait_for(lambda: host_tab.js("fileApi.state().state === 'complete' && (fileApi.state().sha256||'').length === 64"), timeout=60)
                expected = await viewer_tab.js("document.querySelector('#file-status').dataset.expected")
                actual = await host_tab.js("fileApi.state().sha256")
                assert expected == actual and len(expected) == 64
                print('DUAL_FILE_XJF_RECEIVED 8 MiB sha256 matches from 147', flush=True)

                await host_tab.js("fileApi.send('xjf-到-147-2MiB.bin', 2097152)")
                await wait_for(lambda: viewer_tab.js("fileApi.state().state === 'complete' && (fileApi.state().sha256||'').length === 64"), timeout=60)
                back_expected = await host_tab.js("document.querySelector('#file-status').dataset.expected")
                back_actual = await viewer_tab.js("fileApi.state().sha256")
                assert back_expected == back_actual
                print('DUAL_FILE_147_RECEIVED 2 MiB sha256 matches from xj-f', flush=True)

                await viewer_tab.js("fileApi.send('147-到-xjf-8MiB.bin', 8388608)")
                await wait_for(lambda: viewer_tab.js("fileApi.state().state === 'rejected' || fileApi.state().state === 'delivered'"))
                assert await viewer_tab.js("fileApi.state().state === 'rejected' && fileApi.state().reason === 'conflict'")
                print('DUAL_FILE_DUPLICATE_REFUSED', flush=True)

                await viewer_tab.js("fileApi.send('取消样本-跨机.bin', 33554432).then(() => fileApi.cancel())")
                await wait_for(lambda: viewer_tab.js("fileApi.state().state === 'cancelled'"))
                await asyncio.sleep(0.8)
                assert await host_tab.js("fileApi.state().name !== '取消样本-跨机.bin' || fileApi.state().state !== 'complete'")
                print('DUAL_FILE_CANCEL_NO_COMPLETION', flush=True)
            finally:
                for tab in (host_tab, viewer_tab):
                    if tab:
                        await tab.close()
                if host_proc.returncode is None:
                    host_proc.kill()
                    await host_proc.wait()
                if remote.returncode is None:
                    remote.kill()
                    await remote.wait()
                assert host_proc.returncode is not None
    finally:
        if tunnel and tunnel.returncode is None:
            tunnel.kill()
            await tunnel.wait()
        import base64
        cleanup = (
            "$mine = Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
            "Where-Object { $_.CommandLine -match 'rc-edge-file' }; "
            "$mine | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
            "Start-Sleep -Seconds 2; "
            f"Remove-Item '{REMOTE_PROFILE}' -Recurse -Force -ErrorAction SilentlyContinue; "
            "$left = (Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
            "Where-Object { $_.CommandLine -match 'rc-edge-file' } | Measure-Object).Count; "
            "if ($left -eq 0 -and -not (Test-Path "
            f"'{REMOTE_PROFILE}')) {{ 'CLEAN' }} else {{ 'LEFTOVER' }}")
        encoded = base64.b64encode(cleanup.encode('utf-16-le')).decode()
        portrait = await asyncio.create_subprocess_exec(
            *SSH, '-o', 'ClearAllForwardings=yes', TARGET,
            f'powershell -NoProfile -EncodedCommand {encoded}',
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await portrait.communicate()
        verdict = out.decode(errors='replace').strip()
        assert verdict == 'CLEAN', verdict
        print('147_CLEAN staging and headless edge removed', flush=True)
        if signal_port:
            with socket.socket() as sock:
                sock.settimeout(1)
                assert sock.connect_ex(('127.0.0.1', signal_port)) != 0
            print('DUAL_FILE_PORTS_CLOSED', flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-147-file-channel'] or not __debug__:
        raise SystemExit('requires xj-f, assertions enabled, and explicit --authorized-147-file-channel')
    base = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='rc-dual-file-', dir=base) as tmp:
        asyncio.run(asyncio.wait_for(run(Path(tmp)), 180))
    print('DUAL_FILE_CHANNEL_PASS', flush=True)
