"""Run two real Edge pages against an ephemeral loopback signal server."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from urllib.parse import quote, urlencode
from uuid import uuid4
from aiohttp.test_utils import TestServer
from websockets.asyncio.client import connect
from signal_server import create_app


async def wait(check):
    async with asyncio.timeout(20):
        while not (result := await check()):
            await asyncio.sleep(.15)
        return result


async def run():
    edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
    token = secrets.token_urlsafe(24)
    turn = os.getenv('LOCAL_TURN_PROBE')
    candidate = 'relay' if turn else 'host'
    share = os.getenv('LOCAL_SHARE_PROBE') == '1'
    media = os.getenv('LOCAL_MEDIA_PROBE') == '1'
    revoke = os.getenv('LOCAL_MEDIA_REVOKE') == '1'
    view_only = os.getenv('LOCAL_MEDIA_VIEW_ONLY') == '1'
    clipboard = os.getenv('LOCAL_CLIPBOARD_PROBE') == '1'
    files = os.getenv('LOCAL_FILE_PROBE') == '1'
    if clipboard and not (media and revoke):
        raise ValueError('Clipboard fixture requires local scoped media probe')
    if files and not (media and revoke):
        raise ValueError('File fixture requires local scoped media probe')
    if view_only and not revoke:
        raise ValueError('View-only probe requires persisted authorization')
    system_input = os.getenv('LOCAL_SYSTEM_INPUT_PROBE') == '1'
    fullscreen = os.getenv('LOCAL_FULLSCREEN_PROBE') == '1'
    composed = system_input or fullscreen or os.getenv('LOCAL_COMPOSED_PROBE') == '1'
    native = composed or os.getenv('LOCAL_NATIVE_PROBE') == '1'
    wan_native_check = os.getenv('WAN_NATIVE_CHECK') == '1'
    if revoke and (not media or turn or share or native or any(value and key.startswith('WAN_') for key, value in os.environ.items())):
        raise ValueError('Media revocation probe requires synthetic direct loopback')
    if composed and (turn or any(value and key.startswith('WAN_') for key, value in os.environ.items())):
        raise ValueError('Composed desktop test requires direct loopback only')
    if native and (share or media or any(os.getenv(k) == '1' for k in ('LOCAL_PROBE_FIXTURE', 'WAN_PROBE_FIXTURE', 'WAN_PROBE_HOST', 'WAN_PROBE_RELAY', 'WAN_PROBE_JOIN'))):
        raise ValueError('Native fixture only supports isolated loopback')
    title = 'WebRTC fixture ' + secrets.token_hex(8)
    launch = ['--headless=new'] if not share else [f'--auto-select-tab-capture-source-by-title={title}']
    if share and (media or turn or any(os.getenv(k) for k in ('LOCAL_PROBE_FIXTURE', 'WAN_PROBE_FIXTURE', 'WAN_PROBE_HOST', 'WAN_PROBE_RELAY', 'WAN_PROBE_JOIN'))):
        raise ValueError('The display capture probe only supports isolated loopback')
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        options = {}
        viewer_ticket = token
        if revoke:
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '004-desktop'))
            from device_grants import DeviceGrants
            from device_identity import DeviceIdentity
            from device_proof_http import proof_app
            from device_proof_tls import serve_proof_fixture
            from device_proof_worker import prove_in_process
            from windows_identity import WindowsIdentity
            db_path = root / 'grants.sqlite'
            reader, writer = DeviceGrants(db_path), DeviceGrants(db_path)
            host_id = uuid4()
            identity = DeviceIdentity(reader, host_id)
            client_path = root / 'client.sqlite'
            public = WindowsIdentity(client_path).public()
            viewer_id = identity.approve(public, control=not view_only)
            scope = 'view' if view_only else 'control'
            verified = asyncio.Queue(maxsize=1)
            async with serve_proof_fixture(proof_app(identity, verified), root / 'proof-tls') as (url, ca):
                if not await prove_in_process(client_path, url, ca, host_id, scope):
                    raise AssertionError('Loopback HTTPS device proof rejected')
                lease = verified.get_nowait()
            assert (lease.peer, lease.scope) == (viewer_id, scope)
            viewer_ticket = secrets.token_urlsafe(24)
            options['viewer_ticket'] = viewer_ticket
            options['viewer_allowed'] = lambda: reader.current(lease)
            options['viewer_control'] = lease.scope == 'control'
        proc = subprocess.Popen([str(edge), *launch, '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0', f'--user-data-dir={root}', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            async def debug_url():
                marker = root / 'DevToolsActivePort'
                try:
                    lines = marker.read_text(encoding='ascii').splitlines()
                except (FileNotFoundError, PermissionError):
                    return None
                if len(lines) >= 2:
                    return f'ws://127.0.0.1:{lines[0]}{lines[1]}'

            async with TestServer(create_app(token, **options)) as srv, connect(await wait(debug_url)) as cdp:
                serial = 0

                async def assert_denied(role, credential):
                    from aiohttp import ClientSession, WSServerHandshakeError
                    async with ClientSession() as client:
                        try:
                            async with client.ws_connect(srv.make_url('/signal').with_query(role=role, token=credential)):
                                raise AssertionError('Unexpected signaling admission')
                        except WSServerHandshakeError as error:
                            assert error.status == 403

                if revoke:
                    await assert_denied('viewer', token)
                    await assert_denied('host', viewer_ticket)

                async def call(method, params, session=None):
                    nonlocal serial
                    serial += 1
                    request = dict(id=serial, method=method, params=params)
                    if session:
                        request['sessionId'] = session
                    await cdp.send(json.dumps(request))
                    async with asyncio.timeout(8):
                        while True:
                            reply = json.loads(await cdp.recv())
                            if reply.get('id') == serial:
                                if 'error' in reply:
                                    raise RuntimeError(reply['error'])
                                return reply['result']

                async def page(role, url=None):
                    query = '?' + urlencode({'localTurn': turn}) if turn else ''
                    target = await call('Target.createTarget', {'url': url or str(srv.make_url('/')) + query + f'#{role}:{token}'})
                    return (await call('Target.attachToTarget', {**target, 'flatten': True}))['sessionId']

                async def evaluate(session, expression):
                    result = await call('Runtime.evaluate', {'expression': expression, 'returnByValue': True}, session)
                    return result.get('result', {}).get('value')

                if os.getenv('WAN_PROBE_HOST') == '1':
                    links = dict(line.split(': ', 1) for line in Path('wan-links.txt').read_text().splitlines())
                    mode = os.getenv('WAN_PROBE_MODE', 'auto')
                    url = links[f'{mode} host']
                    wan_native = os.getenv('WAN_NATIVE_HOST') == '1'
                    if wan_native and os.getenv('WAN_NATIVE_FALLBACK') == '1':
                        url = url.replace('?mode=auto#', '?mode=fallback#', 1)
                    elif wan_native and os.getenv('WAN_NATIVE_TCP') == '1':
                        url = url.replace('?mode=auto#', '?mode=relay-tcp#', 1)
                    print('WAN_MODE=' + url.split('?mode=', 1)[1].split('#', 1)[0], flush=True)
                    if wan_native:
                        base, fragment = url.split('#', 1)
                        url = base + '&demo=native#' + fragment
                    host = await page('host', url)
                    async def waiting():
                        log = await evaluate(host, "document.querySelector('#log')?.textContent")
                        return log and '等待另一端' in log
                    await wait(waiting)
                    if wan_native:
                        from native_bridge import serve_wan
                        await serve_wan(host, evaluate)
                        return
                    print('WAN_HOST_READY', flush=True)
                    previous = ''
                    async with asyncio.timeout(1800):
                        while True:
                            log = await evaluate(host, "document.querySelector('#log')?.textContent") or ''
                            if log != previous:
                                print(log[len(previous):], end='', flush=True)
                                previous = log
                            await evaluate(host, "if (typeof channel !== 'undefined' && channel && !channel.probeEcho) { const active = channel; active.probeEcho = true; active.addEventListener('message', () => { if (active.readyState === 'open') active.send('电脑已收到，双向传输成功'); }); }")
                            if '信令已断开' in log:
                                return
                            await asyncio.sleep(.2)
                local_fixture = os.getenv('LOCAL_PROBE_FIXTURE') == '1'
                fixture = local_fixture or os.getenv('WAN_PROBE_FIXTURE') == '1'
                if fixture:
                    mode = os.getenv('WAN_PROBE_MODE', 'auto')
                    links = {} if local_fixture else dict(line.split(': ', 1) for line in Path('wan-links.txt').read_text().splitlines())
                    def fixture_url(role):
                        if local_fixture:
                            assert mode == 'direct' or turn
                            query = {'fixture': 'no-direct'}
                            if mode != 'direct':
                                query['localTurn'] = turn
                            return str(srv.make_url('/')) + '?' + urlencode(query) + f'#{role}:{token}'
                        before, fragment = links[f'{mode} {role}'].split('#', 1)
                        return before + '&fixture=no-direct#' + fragment
                    host, viewer = await page('host', fixture_url('host')), await page('viewer', fixture_url('viewer'))
                    candidate = None
                    for tab in (host, viewer):
                        await wait(lambda: evaluate(tab, "ws.readyState === WebSocket.OPEN && document.querySelector('#log').textContent.includes('测试夹具：')"))
                    if mode == 'direct':
                        for tab in (host, viewer):
                            await wait(lambda: evaluate(tab, "pc && pc.remoteDescription && !pc.remoteDescription.sdp.includes('a=candidate:')"))
                        await asyncio.sleep(5)
                        for tab in (host, viewer):
                            assert await evaluate(tab, "ws.readyState === WebSocket.OPEN && pc && pc.connectionState !== 'connected' && document.querySelector('#send').disabled")
                        print('PASS: direct-only control had no exchanged candidates or data channel; signaling stayed open', flush=True)
                        return
                elif os.getenv('WAN_PROBE_RELAY') == '1':
                    links = dict(line.split(': ', 1) for line in Path('wan-links.txt').read_text().splitlines())
                    candidate = 'relay'
                    host, viewer = await page('host', links['relay host']), await page('viewer', links['relay viewer'])
                elif wan_native_check:
                    links = dict(line.split(': ', 1) for line in Path('wan-links.txt').read_text().splitlines())
                    base, fragment = links['auto host'].split('#', 1)
                    assert base == 'https://hs.xjann.cn:18765/?mode=auto'
                    tcp = os.getenv('WAN_NATIVE_TCP') == '1'
                    fallback = os.getenv('WAN_NATIVE_FALLBACK') == '1'
                    if tcp:
                        base = base.replace('mode=auto', 'mode=relay-tcp')
                    if fallback:
                        assert not tcp
                        base = base.replace('mode=auto', 'mode=fallback')
                    host = await page('host', base + '&demo=native#' + fragment)
                    viewer = await page('viewer', base.split('?')[0] + '?join=1&demo=native' + ('&mode=fallback' if fallback else '&mode=relay-tcp' if tcp else ''))
                    await wait(lambda: evaluate(viewer, "!!document.querySelector('form')"))
                    code = links['auto viewer'].split('#viewer:', 1)[1]
                    await evaluate(viewer, "document.querySelector('input').value = " + json.dumps(code) + "; document.querySelector('form').requestSubmit(); true")
                    candidate = 'relay' if tcp else None
                elif os.getenv('WAN_PROBE_JOIN') == '1':
                    links = dict(line.split(': ', 1) for line in Path('wan-links.txt').read_text().splitlines())
                    mode = os.getenv('WAN_PROBE_MODE', 'auto')
                    host = await page('host', links[f'{mode} host'])
                    viewer = await page('viewer', links[f'{mode} viewer'].split('?', 1)[0] + '?join=1&mode=' + mode)
                    await wait(lambda: evaluate(viewer, "!!document.querySelector('form')"))
                    code = links['auto viewer'].split('#viewer:', 1)[1]
                    await evaluate(viewer, "document.querySelector('input').value = " + json.dumps(code) + "; document.querySelector('form').requestSubmit(); true")
                    candidate = 'host' if mode == 'direct' else None
                else:
                    if media or share or native:
                        assert not turn or native
                        mode = 'native' if native else 'share' if share else 'canvas'
                        query = {'demo': mode}
                        if clipboard:
                            query['clipboardFixture'] = '1'
                        if files:
                            query['fileFixture'] = '1'
                        if turn:
                            query['localTurn'] = turn
                        if os.getenv('LOCAL_NATIVE_FALLBACK') == '1':
                            assert native and turn
                            query.update(mode='fallback', fixture='no-direct')
                        base = str(srv.make_url('/')) + '?' + urlencode(query)
                        if share:
                            source = await page('fixture', 'data:text/html,' + quote(f'<title>{title}</title><body style="background:#0000e0">'))
                            await wait(lambda: evaluate(source, f'document.title === {json.dumps(title)}'))
                        host, viewer = await page('host', base + f'#host:{token}'), await page('viewer', base + f'#viewer:{viewer_ticket}')
                        if share:
                            await wait(lambda: evaluate(host, "document.querySelector('#share')?.disabled === false"))
                            await call('Page.bringToFront', {}, host)
                            await call('Runtime.evaluate', {'expression': "document.querySelector('#share').click()", 'userGesture': True}, host)
                    else:
                        host, viewer = await page('host'), await page('viewer')
                async def ready():
                    for tab in (host, viewer):
                        if not await evaluate(tab, "document.querySelector('#send')?.disabled === false && document.querySelector('#log')?.textContent.includes('ICE:')"):
                            return False
                    return True
                try:
                    await wait(ready)
                    if os.getenv('LOCAL_NATIVE_FALLBACK') == '1':
                        for tab in (host, viewer):
                            assert await evaluate(tab, "ws.readyState === WebSocket.OPEN && pc.getConfiguration().iceTransportPolicy === 'relay' && document.querySelector('#log').textContent.includes('自动改用 TCP TURN') && document.querySelector('#log').textContent.includes('仅发布中继候选（0）')")
                    if wan_native_check and os.getenv('WAN_NATIVE_FALLBACK') == '1':
                        for tab in (host, viewer):
                            assert await evaluate(tab, "mode === 'fallback' && !retried && pc.getConfiguration().iceTransportPolicy === 'all'")
                except TimeoutError:
                    for tab in (host, viewer):
                        print(await evaluate(tab, "document.querySelector('#log')?.textContent"), flush=True)
                        print(await evaluate(tab, "[pc?.localDescription, pc?.remoteDescription].map(d => (d?.sdp || '').split(String.fromCharCode(10)).filter(l => l.startsWith('a=candidate:')).map(l => l.split(' ')[7]))"), flush=True)
                    raise
                for tab in (host, viewer):
                    await evaluate(tab, "document.querySelector('#send').click()")
                if clipboard:
                    for tab in (host, viewer):
                        await evaluate(tab, "document.querySelector('#clip-enable').click()")
                    if view_only:
                        for tab in (host, viewer):
                            assert await evaluate(tab, "document.querySelector('#clip-enable').disabled")
                    else:
                        for tab in (host, viewer):
                            await wait(lambda: evaluate(tab, "document.querySelector('#clip-send')?.disabled === false"))
                        for sender, receiver, text in ((host, viewer, '中文\n双行'), (viewer, host, '回程🙂\n末尾')):
                            await evaluate(sender, f"document.querySelector('#clip-text').value={json.dumps(text)}; document.querySelector('#clip-send').click()")
                            await wait(lambda: evaluate(receiver, f"document.querySelector('#clip-received').textContent === {json.dumps(text)}"))
                        for tab in (host, viewer):
                            assert await evaluate(tab, "document.querySelector('#clip-received').dataset.count === '1'")
                        await evaluate(viewer, "document.querySelector('#clip-enable').click()")
                        await wait(lambda: evaluate(host, "document.querySelector('#clip-send').disabled"))
                        assert await evaluate(viewer, "document.querySelector('#clip-received').textContent === ''")
                    print('PASS: clipboard fixture opt-in and permissions checked', flush=True)
                if files:
                    if view_only:
                        for tab in (host, viewer):
                            assert await evaluate(tab, "Boolean(window.fileApi)"), 'file fixture missing'
                            assert await evaluate(tab, "document.querySelector('#file-enable').disabled && document.querySelector('#file-send').disabled"), 'view-only file controls enabled'
                            assert await evaluate(tab, "fileApi.enable() === false"), 'view-only file opt-in was accepted'
                        print('PASS: view-only viewer has no file-transfer controls', flush=True)
                    else:
                        for tab in (host, viewer):
                            assert await evaluate(tab, "Boolean(window.fileApi) && fileApi.enable()")
                        await wait(lambda: evaluate(host, "fileApi.state().local && fileApi.state().remote"))
                        await evaluate(host, "fileApi.send('固定样本-1MiB.bin', 1048576)")
                        await wait(lambda: evaluate(viewer, "fileApi.state().state === 'complete' && (fileApi.state().sha256 || '').length === 64"))
                        expected = await evaluate(host, "document.querySelector('#file-status').dataset.expected")
                        actual = await evaluate(viewer, "fileApi.state().sha256")
                        assert expected == actual and len(expected) == 64, (expected, actual)
                        sent = await evaluate(viewer, "fileApi.state().name")
                        assert sent == '固定样本-1MiB.bin'
                        print(f'PASS: 1 MiB synthetic file transferred over the data channel, sha256 verified', flush=True)
                        await evaluate(viewer, "fileApi.send('回程-64KiB.bin', 65536)")
                        await wait(lambda: evaluate(host, "fileApi.state().state === 'complete' && (fileApi.state().sha256 || '').length === 64"))
                        back_expected = await evaluate(viewer, "document.querySelector('#file-status').dataset.expected")
                        back_actual = await evaluate(host, "fileApi.state().sha256")
                        assert back_expected == back_actual, (back_expected, back_actual)
                        print('PASS: reverse-direction file transfer verified', flush=True)
                        await evaluate(host, "fileApi.send('固定样本-1MiB.bin', 1048576)")
                        await wait(lambda: evaluate(host, "fileApi.state().state === 'rejected' || fileApi.state().state === 'delivered'"))
                        assert await evaluate(host, "fileApi.state().state === 'rejected' && fileApi.state().reason === 'conflict'"), 'duplicate name must be refused'
                        print('PASS: duplicate file name refused instead of overwritten', flush=True)
                        await evaluate(host, "fileApi.send('取消样本.bin', 4194304).then(() => fileApi.cancel())")
                        await wait(lambda: evaluate(host, "fileApi.state().state === 'cancelled'"))
                        await asyncio.sleep(0.5)
                        assert await evaluate(viewer, "fileApi.state().name !== '取消样本.bin' || fileApi.state().state !== 'complete'"), 'cancelled transfer completed anyway'
                        print('PASS: cancelled transfer stopped without completing', flush=True)
                if media or share:
                    async def video_color():
                        return await evaluate(viewer, """(() => {
                          const v = document.querySelector('video');
                          if (!v || v.readyState < 2 || !v.videoWidth) return null;
                          const c = document.createElement('canvas');
                          c.width = c.height = 1;
                          const ctx = c.getContext('2d'); ctx.drawImage(v, 0, 0, 1, 1);
                          const [r,g,b] = ctx.getImageData(0, 0, 1, 1).data;
                          return b > 120 && b > 2*r && b > 2*g ? 'blue' : g > 120 && g > 2*r && g > 2*b ? 'green' : null;
                        })()""")
                    async def has_color(expected):
                        return await video_color() == expected
                    await wait(lambda: has_color('blue'))
                    if share:
                        assert await evaluate(host, "sharedStream.getVideoTracks()[0].getSettings().displaySurface === 'browser'")
                        await evaluate(source, "document.body.style.background = '#00e000'")
                    elif view_only:
                        assert await evaluate(viewer, "document.querySelector('#demo-toggle').disabled"), 'view-only control button enabled'
                        assert await evaluate(viewer, "channel.send('demo:toggle-color'); channel.send('view-only-test-marker'); true")
                        await wait(lambda: evaluate(host, "document.querySelector('#log').textContent.includes('收到：view-only-test-marker')"))
                        assert await evaluate(host, 'demoGreen === false')
                        assert await has_color('blue')
                        print('PASS: view-only viewer decoded video, but host rejected a direct data-channel command', flush=True)
                    else:
                        assert await evaluate(viewer, "(() => {const b=document.querySelector('#demo-toggle'); if (!b || b.disabled) return false; b.click(); return true;})()")
                    if not view_only:
                        await wait(lambda: has_color('green'))
                        print('PASS: viewer decoded blue and green frames from the Edge tab share' if share else 'PASS: viewer decoded blue video; viewer click changed host canvas and decoded video to green', flush=True)
                for tab, peer in ((host, 'viewer'), (viewer, 'host')):
                    async def delivery():
                        log = await evaluate(tab, "document.querySelector('#log')?.textContent")
                        return log if (not candidate or f'ICE: {candidate} → {candidate}' in log) and f'收到：来自 {peer} 的测试消息' in log else None
                    log = await wait(delivery)
                    ice = next(line for line in log.splitlines() if line.startswith('ICE:'))
                    if fixture:
                        assert 'relay' in ice, ice
                        assert await evaluate(tab, "pc.getConfiguration().iceTransportPolicy === 'all'")
                    print(f'PASS: {ice.replace(chr(8594), "->")}; received data from {peer}')
                if native or wan_native_check:
                    await wait(lambda: evaluate(viewer, "document.querySelector('#native-click')?.disabled === false"))
                    from native_bridge import exercise
                    await exercise(host, viewer, evaluate, wait, wan=wan_native_check, composed=composed, system_input=system_input, fullscreen=fullscreen)
                if revoke:
                    await assert_denied('viewer', viewer_ticket)
                    print('PASS: verified device admitted once; role swaps and repeat admission denied', flush=True)
                    assert await evaluate(host, "(window.probeRevokedTrack = demoStream.getVideoTracks()[0]).readyState === 'live'")
                    assert await evaluate(viewer, "document.querySelector('video').srcObject !== null && document.querySelector('#demo-toggle').disabled === " + json.dumps(view_only))
                    writer.revoke(viewer_id)
                    writer.grant(viewer_id, control=not view_only)
                    assert reader.open(viewer_id, 'view') != lease
                    await wait(lambda: evaluate(host, "probeRevokedTrack.readyState === 'ended' && pc === null && channel === null"))
                    await wait(lambda: evaluate(viewer, "document.querySelector('video').srcObject === null && pc === null && channel === null && document.querySelector('#demo-toggle').disabled"))
                    await assert_denied('viewer', viewer_ticket)
                    print('PASS: revocation stopped the sending track, cleared the viewer, disabled commands and denied reconnect', flush=True)
                if share:
                    assert await evaluate(host, "(window.probeShareTrack = sharedStream.getVideoTracks()[0]).readyState === 'live'")
                    await evaluate(viewer, 'ws.close(); true')
                    await wait(lambda: evaluate(host, "window.probeShareTrack.readyState === 'ended' && sharedStream === null && document.querySelector('#share').disabled"))
                    print('PASS: viewer disconnect stopped tab sharing', flush=True)
                if fixture:
                    for tab in (host, viewer):
                        await evaluate(tab, "pc.close(); ws.close(); true")
                    await asyncio.sleep(1)
        finally:
            subprocess.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
            proc.wait(timeout=8)


if __name__ == '__main__':
    asyncio.run(run())
