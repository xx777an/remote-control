"""Authorized 147 -> xj-f real input test: one click and one fixed string, into a throwaway fixture window."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading
from urllib.parse import urlencode

import aiohttp

from device_proof_tls import serve_proof_fixture
from signal_server import create_app

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / '004-desktop'))
from input_agent import InputAgent

EDGE = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
SSH = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5',
       '-o', 'ExitOnForwardFailure=yes', '-o', 'ForwardAgent=no', '-i', str(Path.home() / '.ssh' / 'id_ed25519_147')]
TARGET = 'Administrator@192.168.6.3'
REMOTE_PROFILE = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rc-edge-input'
REMOTE_EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'


class Tab:
    def __init__(self, session, ws):
        self.session, self.ws, self.seq = session, ws, 0

    @classmethod
    async def open(cls, port, url, deadline=30):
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
            message = json.loads(await asyncio.wait_for(self.ws.receive_str(), 25))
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
        if await predicate():
            return True
        await asyncio.sleep(interval)
    raise TimeoutError('condition not met')


async def run(agent, root):
    host_ticket, viewer_ticket = (secrets.token_urlsafe(24) for _ in range(2))
    input_token = secrets.token_urlsafe(18)
    from device_grants import DeviceGrants
    from uuid import uuid4
    grants = DeviceGrants(root / 'grants.sqlite')
    peer = uuid4()
    grants.grant(peer, control=True)
    lease = grants.open(peer, 'control')
    app = create_app(host_ticket, viewer_ticket=viewer_ticket, viewer_control=True,
                     viewer_allowed=lambda: grants.current(lease), require_tls=True,
                     input_hook=agent.run_once, input_token=input_token)
    tunnel = remote = host_proc = None
    host_tab = viewer_tab = None
    try:
        async with serve_proof_fixture(app, root / 'signal') as (url, ca):
            port = url.port
            tunnel = await asyncio.create_subprocess_exec(
                *SSH, '-N', '-R', f'127.0.0.1:{port}:127.0.0.1:{port}', '-L', '127.0.0.1:9224:127.0.0.1:9224',
                TARGET, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE)
            await asyncio.sleep(2)
            assert tunnel.returncode is None, 'tunnel closed'
            remote = await asyncio.create_subprocess_exec(
                *SSH, TARGET,
                f'"{REMOTE_EDGE}" --headless=new --ignore-certificate-errors --remote-debugging-port=9224 '
                f'--user-data-dir={REMOTE_PROFILE} --no-first-run --no-default-browser-check about:blank',
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            base = str(url).rstrip('/') + '/?' + urlencode({'demo': 'canvas', 'inputToken': input_token})
            host_url = base + f'#host:{host_ticket}'
            viewer_url = str(url).rstrip('/') + '/?' + urlencode({'demo': 'canvas'}) + f'#viewer:{viewer_ticket}'
            host_proc = await asyncio.create_subprocess_exec(
                str(EDGE), '--headless=new', '--ignore-certificate-errors', '--remote-debugging-port=9222',
                f'--user-data-dir={root / "edge-host"}', '--no-first-run', '--no-default-browser-check', 'about:blank',
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            host_tab = await Tab.open(9222, host_url)
            viewer_tab = await Tab.open(9224, viewer_url)

            async def ready():
                for tab in (host_tab, viewer_tab):
                    if not await tab.js("document.querySelector('#send')?.disabled === false"):
                        return False
                return await host_tab.js("document.querySelector('#log').textContent.includes('ICE:')")

            await wait_for(ready, timeout=30)
            for tab in (host_tab, viewer_tab):
                await tab.js("document.querySelector('#send').click()")
            assert await viewer_tab.js("channel.readyState === 'open'")
            print('REMOTE_INPUT_LINK_READY data channel open between 147 and xj-f', flush=True)

            await viewer_tab.js("channel.send('fixture:input'); true")
            await wait_for(lambda: viewer_tab.js(
                "(document.querySelector('#log')?.textContent || '').includes('fixture:input-result')"), timeout=25)
            verdict = await viewer_tab.js(
                "(document.querySelector('#log').textContent.match(/fixture:input-result:(\\w+)/) || [])[1]")
            assert verdict == 'OK', verdict
            print('REMOTE_INPUT_RESULT_OK 147 triggered the fixed input on xj-f', flush=True)
    finally:
        for tab in (host_tab, viewer_tab):
            if tab:
                await tab.close()
        for proc in (host_proc, remote):
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
        if tunnel and tunnel.returncode is None:
            tunnel.kill()
            await tunnel.wait()
        import base64
        cleanup = ("$mine = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'msedge.exe' -and "
                   "$_.CommandLine -match 'rc-edge-input' }; "
                   "$mine | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
                   "Start-Sleep -Seconds 2; "
                   f"Remove-Item '{REMOTE_PROFILE}' -Recurse -Force -ErrorAction SilentlyContinue; "
                   "$left = (Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'msedge.exe' -and "
                   "$_.CommandLine -match 'rc-edge-input' } | Measure-Object).Count; "
                   f"if ($left -eq 0 -and -not (Test-Path '{REMOTE_PROFILE}')) {{ 'CLEAN' }} else {{ 'LEFTOVER' }}")
        encoded = base64.b64encode(cleanup.encode('utf-16-le')).decode()
        clean = await asyncio.create_subprocess_exec(
            *SSH, '-o', 'ClearAllForwardings=yes', TARGET, f'powershell -NoProfile -EncodedCommand {encoded}',
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, _ = await clean.communicate()
        assert out.decode(errors='replace').strip() == 'CLEAN', out
        print('147_CLEAN headless edge and profile removed', flush=True)


def main():
    agent = InputAgent()
    assert agent.claim(), 'fixture window could not take the foreground'
    done = threading.Event()
    failure = {}

    def worker():
        try:
            asyncio.run(asyncio.wait_for(run(agent, Path(tmp_dir)), 180))
        except Exception as error:  # noqa: BLE001 - reported below
            failure['error'] = error
        finally:
            done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    agent.pump_until(done.is_set, 190)
    trace = agent.trace
    agent.close()
    if 'error' in failure:
        raise failure['error']
    assert trace, 'fixture never received the injected input'
    assert trace.get('entry') == agent.guard.SAMPLE, trace
    assert trace.get('clicks_seen'), trace
    assert trace.get('text') == agent.guard.SAMPLE, trace
    print('XJF_REAL_INPUT click + fixed text landed in the fixture window', flush=True)
    print(json.dumps(trace, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-147-input'] or not __debug__:
        raise SystemExit('requires xj-f, assertions enabled, and explicit --authorized-147-input')
    with tempfile.TemporaryDirectory(prefix='rc-dual-input-', dir=Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch') as tmp_dir:
        main()
    print('REMOTE_REAL_INPUT_PASS', flush=True)
