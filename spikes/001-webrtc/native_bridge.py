"""Test-only CDP bridge to a private child process; no network listener."""
import asyncio
import base64
import json
from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def fixture(host, evaluate, *, composed=False, system_input=False, fullscreen=False):
    if system_input and not composed:
        raise ValueError('System input requires the composed fixture')
    script = (Path(__file__).parent.parent / '004-desktop' / 'ComposedWorker.ps1'
              if composed else Path(__file__).with_name('native-window-worker.ps1'))
    worker = await asyncio.create_subprocess_exec(
        'powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass',
        '-File', str(script), *(['-SystemInput'] if system_input else []),
        *(['-FullScreen'] if fullscreen else []),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024,
    )

    async def request(command):
        worker.stdin.write(command.encode('ascii') + b'\n')
        async with asyncio.timeout(22 if system_input else 10):
            await worker.stdin.drain()
            result = await worker.stdout.readline()
        if not result:
            raise RuntimeError('Native fixture closed its pipe')
        return result.strip().decode('ascii')

    async def feed_frame():
        png = await request('frame')
        if not base64.b64decode(png, validate=True).startswith(b'\x89PNG\r\n\x1a\n'):
            raise RuntimeError('Invalid fixture PNG')
        await evaluate(host, """(() => {
            const canvas = nativeCanvas;
            if (!canvas) return;
            const image = new Image();
            image.onload = () => {
                if (nativeCanvas === canvas) canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
            };
            image.src = "data:image/png;base64," + """ + json.dumps(png) + '; })()')

    try:
        yield request, feed_frame
    finally:
        worker.stdin.close()
        try:
            await asyncio.wait_for(worker.wait(), 5)
        except TimeoutError:
            if worker.returncode is None:
                worker.kill()
            await worker.wait()
    if worker.returncode != 0:
        raise RuntimeError(f'Native fixture exited with {worker.returncode}')


async def serve_wan(host, evaluate):
    async with fixture(host, evaluate) as (request, feed_frame):
        assert await request('fixture:unknown') == 'rejected'
        print('WAN_NATIVE_READY', flush=True)
        previous = ''
        async with asyncio.timeout(900):
            while await evaluate(host, 'ws.readyState === WebSocket.OPEN'):
                status = await evaluate(host, "document.querySelector('#log').textContent.split(String.fromCharCode(10)).filter(l => /^(本端 ICE 候选：|ICE 服务器错误：|ICE:|直连未成功，自动改用 TCP TURN$|connecting$|connected$|failed$|另一端已退出$)/.test(l)).join(String.fromCharCode(10))") or ''
                if status != previous:
                    print(status[len(previous):].lstrip(), flush=True)
                    previous = status
                if await evaluate(host, "channel?.readyState === 'open' && !!nativeCanvas"):
                    if await evaluate(host, "nativeCommands.delete('fixture:click')"):
                        assert await request('fixture:click') == 'clicked'
                        print('WAN_NATIVE_CLICK_RECEIVED', flush=True)
                    await feed_frame()
                await asyncio.sleep(.18)


async def exercise(host, viewer, evaluate, wait, *, wan=False, composed=False, system_input=False, fullscreen=False):
    if wan and (composed or system_input or fullscreen):
        raise ValueError('System input and composed capture are local-only')
    async with fixture(host, evaluate, composed=composed, system_input=system_input, fullscreen=fullscreen) as (request, feed_frame):
        await verify(host, viewer, evaluate, wait, request, feed_frame, wan=wan, composed=composed, system_input=system_input, fullscreen=fullscreen)


async def verify(host, viewer, evaluate, wait, request, feed_frame, *, wan=False, composed=False, system_input=False, fullscreen=False):
    fx, fy = ((await request('meta')).split() if fullscreen else ('0.75', '0.75'))
    fx, fy = float(fx), float(fy)
    async def color_is(expected):
        await feed_frame()
        return await evaluate(viewer, """(() => {
            const v = document.querySelector('video');
            if (!v || v.readyState < 2 || !v.videoWidth) return null;
            const c = document.createElement('canvas'); c.width = c.height = 1;
            const ctx = c.getContext('2d');
            ctx.drawImage(v, v.videoWidth * """ + repr(fx) + """, v.videoHeight * """ + repr(fy) + """, 1, 1, 0, 0, 1, 1);
            const [r,g,b] = ctx.getImageData(0, 0, 1, 1).data;
            return b > 120 && b > 2*r && b > 2*g ? 'blue' : g > 120 && g > 2*r && g > 2*b ? 'green' : null;
        })()""") == expected

    async def command_from_viewer(name, response):
        button_id = json.dumps('#native-' + name)
        command = 'fixture:' + name
        assert await evaluate(viewer, '(() => { const b = document.querySelector(' + button_id + '); if (b.disabled) return false; b.click(); return true; })()')
        await wait(lambda: evaluate(host, 'nativeCommands.delete(' + json.dumps(command) + ')'))
        actual = await request(command)
        if actual == 'focus-required':
            raise RuntimeError('Test window did not get focus; no input sent')
        assert actual == response, actual

    assert await request('fixture:unknown') == 'rejected'
    await wait(lambda: color_is('blue'))
    if system_input:
        assert await request('fixture:wrong-target') == 'wrong-target-refused'
    await command_from_viewer('click', 'clicked')
    await wait(lambda: color_is('green'))
    if system_input or (not wan and not composed):
        await command_from_viewer('text', 'typed')
    if system_input:
        await wait(lambda: color_is('blue'))
    assert await evaluate(host, "(window.probeNativeTrack = demoStream.getVideoTracks()[0]).readyState === 'live'")
    await evaluate(viewer, 'ws.close(); true')
    await wait(lambda: evaluate(host, "nativeCanvas === null && probeNativeTrack.readyState === 'ended' && nativeCommands.size === 0"))
    if system_input:
        print('PASS: scoped Win32 mouse and keyboard events changed decoded desktop crop blue to green to blue', flush=True)
    elif composed:
        print(('PASS: viewer decoded the whole composed desktop, downscaled to the probe canvas' if fullscreen
               else 'PASS: viewer decoded composed desktop crop before and after an occlusion'), flush=True)
    else:
        print('PASS: actual WinForms video changed blue to green after WebRTC click' + ('' if wan else '; WinForms textbox accepted U+4E2D'), flush=True)
    print('PASS: viewer disconnect stopped video and cleared pending fixture commands', flush=True)
