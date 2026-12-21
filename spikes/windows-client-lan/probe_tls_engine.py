"""Join the real loopback engine to the LAN sidecar and native decoder."""
import asyncio
import os
import re
import shutil
import sys

import probe_engine as engine
from test_lan_backend import Lan


async def check_pointer(writer):
    import ctypes as c
    from ctypes import wintypes as w
    api = c.windll.user32
    api.SetProcessDPIAware()
    def position():
        p = w.POINT()
        if not api.GetCursorPos(c.byref(p)):
            raise RuntimeError('cursor unavailable')
        return p.x, p.y
    before = position()
    last = None
    try:
        for nx in (2500, 7500):
            expected = (nx * (api.GetSystemMetrics(0) - 1) // 10000,
                        5000 * (api.GetSystemMetrics(1) - 1) // 10000)
            writer.write(f'p {nx} 5000'.encode() + bytes([10]))
            await writer.drain()
            for _ in range(25):
                last = position()
                if last == expected:
                    break
                await asyncio.sleep(.08)
            assert last == expected, (last, expected)
            print(f'WINDOWS_POINTER_REACHED {last}', flush=True)
    finally:
        if last is not None and position() == last:
            api.SetCursorPos(*before)


async def verify(http=0, keys=0, cursor=0, *, managed=False, extracted=None, direct=False):
    # Use the same ephemeral certificate setup as the isolated backend tests.
    Lan.setUpClass()
    case = Lan()
    case.channels = None if managed else dict(http=http, input=keys, cursor=cursor)
    try:
        if extracted is not None:
            case.entry = extracted / 'lan_backend.py'
            case.python = extracted / 'runtime/python.exe'
            base_config = case.config

            def video_only_config(*args, **kwargs):
                return dict(base_config(*args, **kwargs), clipboard=False)

            case.config = video_only_config  # Do not access the real clipboard in this probe.
        elif managed:
            from lan_engine import FILES
            source = engine.ROOT / 'spikes/windows-client-lan'
            case.entry = case.root / 'lan_backend.py'
            for name in ('lan_backend.py', 'lan_engine.py'):
                shutil.copy2(source / name, case.root / name)
            if '--motion-60' in sys.argv[1:]:
                candidate = case.root / 'lan_engine.py'
                text = candidate.read_text(encoding='utf-8')
                assert text.count("'--fps', 30,") == 1
                candidate.write_text(text.replace("'--fps', 30,", "'--fps', 60,"), encoding='utf-8')
            bundle = case.root / 'engine'
            (bundle / 'tools').mkdir(parents=True)
            for name in FILES:
                shutil.copy2(engine.TOOLS / name, bundle / 'tools' / name)
            shutil.copy2(source / 'out/vplenc-trial.exe', bundle / 'vplenc-trial.exe')
        if managed:
            scratch = case.root / 'managed leases'
            scratch.mkdir()
            case.environment = dict(os.environ, TMPDIR=str(scratch))
        host, controller, _ = await case.pair()
        if managed:
            assert not any(scratch.iterdir()), 'capture running before authorization'
        if direct:
            import secrets
            password = str(secrets.randbelow(1000000)).zfill(6)
            await case.send(host, 'PASSWORD ' + password)
            await case.send(host, 'ACCEPT')
            await case.expect(host, 'ERROR NO_REQUEST')
            await case.send(controller, 'CONNECT 310000002 ' + password)
        else:
            await case.enable(host)
            await case.send(controller, 'CONNECT 310000002 -')
            await case.expect(host, 'REQUEST 310000001')
            if managed:
                assert not any(scratch.iterdir()), 'capture running while waiting for acceptance'
            await case.send(host, 'ACCEPT')
        await case.expect(host, 'HOST')
        if managed:
            workspace, = scratch.iterdir()
            assert list(workspace.glob('encoder.log.output-*')), 'capture workers did not start'
        view, input_port, cursor_port = map(int, await case.expect(controller, 'VIEW '))
        if managed:
            from probe_warm_http import call, first_idr
            selected, *outputs = map(int, (await asyncio.to_thread(call, view, '/display-tabs')).split())
            assert selected in outputs and len(set(outputs)) == len(outputs), outputs
            for offset in range(0, len(outputs), 8):
                await asyncio.gather(*(asyncio.to_thread(first_idr, view, i) for i in outputs[offset:offset + 8]))
            print('TLS_WARM_DISPLAYS', outputs, flush=True)
        viewer = (extracted or (engine.ROOT / 'spikes/windows-client-lan/out')) / 'viewer/ffdec_client.exe'
        if '--motion-stats' in sys.argv[1:] and os.environ.get('RTC_PROBE_VIEWER'):
            from pathlib import Path
            viewer = Path(os.environ['RTC_PROBE_VIEWER']).resolve(strict=True)
        if managed and extracted and len(outputs) > 1:
            async def decode_output(output):
                child = await asyncio.create_subprocess_exec(
                    str(viewer), '--url', f'http://127.0.0.1:{view}/live?n={output}',
                    '--nopresent', '--seconds', '6', cwd=str(viewer.parent),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                try:
                    raw, _ = await asyncio.wait_for(child.communicate(), 15)
                finally:
                    if child.returncode is None:
                        child.kill()
                        await child.wait()
                text = raw.decode(errors='replace')
                size = re.search(r'decode_mode=d3d11 \(ffmpeg d3d11va (\d+)x(\d+)', text)
                if child.returncode or not size or 'decode_mode:d3d11 ' not in text:
                    raise RuntimeError(text[-3000:])
                return tuple(map(int, size.groups()))
            sizes = await asyncio.gather(*(decode_output(i) for i in outputs[:2]))
            print('TLS_WARM_D3D11', dict(zip(outputs[:2], sizes)), flush=True)
        args = ['--url', f'http://127.0.0.1:{view}/live', '--control', f'127.0.0.1:{view}',
                '--cursor-host', f'127.0.0.1:{cursor_port}', '--cursor-shape', 'host', '--nopresent', '--seconds', '7']
        if '--motion-stats' in sys.argv[1:]:
            args.remove('--nopresent')
        p = await asyncio.create_subprocess_exec(str(viewer), *args, cwd=str(viewer.parent),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        capture = asyncio.create_task(p.communicate())
        try:
            # Check input heartbeat through the attached TLS channel; never inject OS input.
            rd, wr = await asyncio.open_connection('127.0.0.1', input_port)
            try:
                wr.write(b'n' + bytes([10])); await wr.drain()
                if managed and '--pointer-check' in sys.argv[1:]:
                    await check_pointer(wr)
                await asyncio.sleep(8)
                await case.send(host, 'END')
                await case.expect(host, 'CLOSED')
                await case.expect(controller, 'CLOSED')
                if managed:
                    assert not any(scratch.iterdir()), 'capture workspace survived revocation'
                raw, _ = await asyncio.wait_for(asyncio.shield(capture), 13)
            finally:
                wr.close(); await wr.wait_closed()
            text = raw.decode(errors='replace')
            decoded = max(map(int, re.findall(r'decoded\s*=\s*(\d+)', text)), default=0)
            if p.returncode or not decoded or 'decode_mode:d3d11' not in text:
                raise RuntimeError(text[-5500:])
            if '--motion-stats' in sys.argv[1:]:
                for line in text.splitlines():
                    if line.startswith(('== result', 'wire:', 'decoded=', 'decode_call', 'AU queue depth',
                                        'present_gap', 'AU_arrive->onscreen')):
                        print(line, flush=True)
        finally:
            if p.returncode is None:
                p.kill()
            await capture
        print(f'TLS_ENGINE_READY d3d11_decoded={decoded} viewer_closed=1 lease_revoked=1 mode={"password" if direct else "approval"}', flush=True)
    finally:
        try:
            await cleanup(case)
        finally:
            Lan.doClassCleanups()


async def cleanup(case):
    while case._cleanups:
        func, args, kwargs = case._cleanups.pop()
        await func(*args, **kwargs)


if __name__ == '__main__':
    if '--managed' in sys.argv[1:]:
        asyncio.run(verify(managed=True))
    else:
        engine.main(after=lambda *ports: asyncio.run(verify(*ports)))
