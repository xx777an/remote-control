"""Isolated S7.2 WM_DROPFILES -> pinned TLS -> real Explorer fixture (xj-f host)."""
import argparse
import asyncio
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time
from types import SimpleNamespace
from uuid import uuid4

# The read-only embeddable interpreter's ._pth does not add the script dir.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clipboard_session as session
import rtc_drop_session as drag

SCRATCH = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
PAYLOAD = bytes(range(251)) * 3001
CASES = ('black-bar', 'waiting', 'stale', 'file-icon', 'blank', 'child', 'conflict')


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


async def lease_only(reader, *_):
    # Reuse production lease negotiation without initializing any clipboard STA.
    require(not await reader.read(1), 'unexpected clipboard data')


def config(root, name):
    cfg = SimpleNamespace(**json.loads((root / (name + '.json')).read_text(encoding='ascii')))
    for role in ('ca', 'cert', 'key'):
        setattr(cfg, role, str(root / getattr(cfg, role)))
    return cfg


async def controller(root, port, expected, host):
    require(socket.gethostname().casefold() == expected.casefold() != host.casefold(), 'wrong controller')
    print('CONTROLLER', socket.gethostname(), flush=True)
    cfg = config(root, 'connect')
    cfg.port = port
    points = json.loads((root / 'points.json').read_text(encoding='ascii'))
    mailbox = root / 'mailbox'
    mailbox.mkdir()
    notices = asyncio.Queue()
    session.synchronize = lease_only
    session.status = notices.put_nowait
    sync = asyncio.create_task(session.connect(cfg, mailbox=mailbox))
    try:
        async with asyncio.timeout(8):
            while not (mailbox / 'ready').is_file():
                if sync.done():
                    sync.result()
                    raise RuntimeError('lease closed before ready')
                await asyncio.sleep(.02)
        require(notices.get_nowait() == 'SYNC_CONNECTED', 'no production lease')
        for name in CASES:
            o, w, h, x, y = points['file' if name == 'file-icon' else 'blank' if name == 'blank' else 'child']
            directory = root / ('source-' + name)
            directory.mkdir()
            src = directory / (('child' if name == 'conflict' else name) + '-\u6d4b\U0001f680.bin')
            contents = b'not the existing remote bytes' if name == 'conflict' else PAYLOAD
            with src.open('xb') as out:
                out.write(contents)
            if name == 'black-bar':
                x = -1
            result = await asyncio.create_subprocess_exec(str(root / 'event.exe'),
                *map(str, (o, w, h, x, y, name, src)), env=dict(os.environ, RTC_DROP_MAILBOX=str(mailbox)))
            try:
                rc = await asyncio.wait_for(result.wait(), 8)
                require(rc == 0, f'{name}: native fixture exit {rc & 0xffffffff:#x}')
            finally:
                if result.returncode is None:
                    result.kill()
                    await result.wait()
            if name in ('black-bar', 'waiting', 'stale'):
                try:
                    unexpected = await asyncio.wait_for(notices.get(), .35)
                except TimeoutError:
                    require(not (mailbox / 'pending').exists(), name + ': leaked pending drop')
                else:
                    raise RuntimeError(f'{name}: unexpected {unexpected}')
            else:
                want = 'DROP_COPIED' if name in ('blank', 'child') else 'DROP_REJECTED'
                require(await asyncio.wait_for(notices.get(), 8) == want, name + ': unexpected receipt')
            require(src.read_bytes() == contents, name + ': source changed')

            print('CONTROLLER_PASS', name, flush=True)
    finally:
        sync.cancel()
        result, = await asyncio.gather(sync, return_exceptions=True)
        require(isinstance(result, asyncio.CancelledError), result)
        require(not list(mailbox.iterdir()), 'mailbox not cleaned')


def compile_fixture(root, src, out, *flags):
    clang = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
    sp.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
            '-municode', '-static', '-O2', str(HERE / src), '-o', str(root/out), *flags],
           check=True, timeout=90)


def build_event(root):
    wh = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler'
    ff = SCRATCH / 'ffm/ffmpeg-master-latest-win64-gpl-shared'
    compile_fixture(root, 'check_rtc_drop_lan_event.cpp', 'event.exe', '-fms-extensions', '-ffunction-sections',
            '-fdata-sections', '-Wl,--gc-sections', '-I'+str(HERE/'vendor/libvpl/api'),
            '-I'+str(wh/'include'), '-I'+str(ff/'include'), '-L'+str(ff/'lib'),
            '-lavcodec', '-lavutil', '-ld3d11', '-ldxgi', '-ld3dcompiler_47', '-ldxguid',
            '-lole32', '-loleaut32', '-luuid', '-lwinmm', '-lwinhttp', '-lws2_32', '-limm32',
            '-luser32', '-lgdi32', '-lshell32')


def build(root):
    for src, out in [('rtc_drop_shell.cpp', 'resolve.exe'), ('check_rtc_drop_shell_points.cpp', 'points.exe')]:
        compile_fixture(root, src, out, '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi')
    build_event(root)


@contextmanager
def explorer(root, name):
    from check_rtc_drop_shell import U, fixture_windows, run
    require(U.SetProcessDpiAwarenessContext(-4) and U.GetShellWindow(), 'host needs logged-in desktop')
    from input_server import dxgi_output_rect
    dest = root / name
    dest.mkdir()
    child = dest / ('Child-' + chr(0x6d4b) + chr(0x8bd5))
    child.mkdir()
    (dest / 'File.txt').write_bytes(b'fixture only')
    junction = dest / 'Junction'  # Required by the shared stock Explorer point probe.
    sp.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(child)],
           check=True, capture_output=True, timeout=10)
    try:
        sp.Popen([str(Path(os.environ['WINDIR'])/'explorer.exe'), '/n,', str(dest)])
        result = None
        for _ in range(50):
            windows = fixture_windows(name)
            if len(windows) == 1:
                result = run(root/'points.exe', 'explorer', windows[0])
                if result.returncode == 0:
                    break
            time.sleep(.2)
        else:
            raise RuntimeError(('fixture Explorer not ready', windows, result))
        outputs = [(i, rect) for i in range(32) if (rect := dxgi_output_rect(i)) is not None]
        points = {}
        for line in result.stdout.splitlines():
            key, x, y = line.split()
            x, y = int(x), int(y)
            hits = [(i, w, h, x-l, y-t) for i, (l,t,w,h) in outputs if l <= x < l+w and t <= y < t+h]
            require(len(hits) == 1, (line, outputs))
            points[key] = hits[0]
        require({'blank', 'child', 'file'} <= points.keys(), points)
        yield dest, child, points
    finally:
        junction.rmdir()
        for hwnd in fixture_windows(name):
            U.PostMessageW(hwnd, 0x10, 0, 0)
        for _ in range(50):
            if not fixture_windows(name):
                break
            time.sleep(.1)
        else:
            raise RuntimeError('fixture Explorer did not close')


def trust(root):
    from test_clipboard_text import Trust
    try:
        Trust.setUpClass()
        for side, peer in [('listen', 'connect'), ('connect', 'listen')]:
            cfg = dict(vars(Trust.configs[side]), address='127.0.0.1', port=0,
                       files=True, server_name='clip.test', peer_pin=Trust.pins[peer])
            for field in ('ca', 'cert', 'key'):
                file = Path(cfg[field])
                shutil.copyfile(file, root / file.name)
                cfg[field] = file.name
            (root / (side+'.json')).write_text(json.dumps(cfg), encoding='ascii')
    finally:
        Trust.doClassCleanups()


async def host(root, args, remote, name, upload):
    seen = []
    with explorer(root, name) as (dest, child, points):
        geometry = root / 'points.json'
        geometry.write_text(json.dumps(points), encoding='ascii')
        await asyncio.to_thread(upload, [geometry])
        cfg = config(root, 'listen')
        cfg.drop_shell = root / 'resolve.exe'
        real_resolve = drag.resolve_on_host
        real_start = asyncio.start_server
        ready = asyncio.get_running_loop().create_future()
        async def resolve(helper, point):
            actual = await real_resolve(helper, point)
            seen.append((point, actual))
            # Fail closed: no result can write outside our two fixture directories.
            return actual if actual in (dest, child) else None
        async def start(*a, **kw):
            server = await real_start(*a, **kw)
            ready.set_result(server.sockets[0].getsockname()[1])
            return server
        drag.resolve_on_host = resolve
        asyncio.start_server = start
        session.synchronize = lease_only
        listener = asyncio.create_task(session.listener(cfg))
        try:
            done, _ = await asyncio.wait((ready, listener), timeout=5, return_when=asyncio.FIRST_COMPLETED)
            require(done, 'host start timeout')
            if listener in done:
                listener.result()
            port = ready.result()
            cmd = f'& {ps_literal(args.python)} -X utf8 -B "{remote}/check_rtc_drop_lan.py" --worker "{remote}" {port} {ps_literal(args.controller)} {ps_literal(socket.gethostname())}; exit $LASTEXITCODE'
            tunnel = f'127.0.0.1:{port}:127.0.0.1:{port}'
            await asyncio.to_thread(args.ssh, cmd, '-o', 'ExitOnForwardFailure=yes', '-R', tunnel)
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
            drag.resolve_on_host = real_resolve
            asyncio.start_server = real_start
        with socket.socket() as probe:
            probe.settimeout(1)
            require(probe.connect_ex(('127.0.0.1', port)) != 0, 'host listener still open')
        await asyncio.to_thread(args.ssh,
            f"if (netstat -ano -p tcp | Select-String '127[.]0[.]0[.]1:{port} +0[.]0[.]0[.]0:0') {{ exit 1 }}; Write-Output 'TUNNEL_CLOSED'")
        require(seen == [(points['file'], None), (points['blank'], dest),
                         (points['child'], child), (points['child'], child)], seen)
        for folder, case, other in ((dest, 'blank', child), (child, 'child', dest)):
            filename = case + '-\u6d4b\U0001f680.bin'
            require((folder/filename).read_bytes() == PAYLOAD and not (other/filename).exists(), case)
        require({p.name for p in dest.iterdir()} == {child.name, 'File.txt', 'Junction', 'blank-\u6d4b\U0001f680.bin'}
                and {p.name for p in child.iterdir()} == {'child-\u6d4b\U0001f680.bin'}
                and (dest/'File.txt').read_bytes() == b'fixture only', 'unexpected host writes')
        print('HOST_PASS', socket.gethostname(), 'Explorer blank + child; no overwrite; bytes=', len(PAYLOAD),
              'sha256=', hashlib.sha256(PAYLOAD).hexdigest(), flush=True)


def ps_literal(value):
    return "'" + value.replace("'", "''") + "'"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker', nargs=4, help=argparse.SUPPRESS)
    p.add_argument('--peer', required='--worker' not in sys.argv)
    p.add_argument('--identity', type=Path, required='--worker' not in sys.argv)
    p.add_argument('--controller', required='--worker' not in sys.argv)
    p.add_argument('--python', required='--worker' not in sys.argv, help='existing Python on the controller')
    p.add_argument('--remote-ffmpeg', default='C:/rtc', help='read-only directory of matching controller DLLs')
    args = p.parse_args()
    if args.worker:
        root, port, expected, host_name = args.worker
        return asyncio.run(controller(Path(root), int(port), expected, host_name))
    require(not sys.flags.optimize, 'run without -O')
    options = ['-i', str(args.identity), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
               '-o', 'StrictHostKeyChecking=yes']
    def ssh(script, *extra, **kw):
        encoded = base64.b64encode(("$ProgressPreference='SilentlyContinue'; " + script).encode('utf-16-le')).decode('ascii')
        return sp.run(['ssh', *options, *extra, args.peer,
                       'powershell -NoProfile -NonInteractive -EncodedCommand ' + encoded],
                      check=True, timeout=55, **kw)
    args.ssh = ssh
    actual = ssh('[Console]::WriteLine($env:COMPUTERNAME)', capture_output=True).stdout.decode().strip()
    require(actual.casefold() == args.controller.casefold() != socket.gethostname().casefold(), 'wrong SSH host')
    name = 's72-drop-' + uuid4().hex
    remote = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/' + name
    with tempfile.TemporaryDirectory(prefix=name+'-', dir=SCRATCH) as tmp:
        root = Path(tmp)
        build(root)
        trust(root)
        ssh(f"$ErrorActionPreference='Stop'; New-Item -ItemType Directory -Force (Split-Path '{remote}') | Out-Null; New-Item -ItemType Directory '{remote}' | Out-Null")
        try:
            # Linker retains FFmpeg imports even though the fixture never decodes.
            # Copy exact existing DLLs into scratch; do not update the source tree.
            commands = ["$ErrorActionPreference='Stop'"]
            for dll in sorted((HERE.parent/'spikes/005-video/cpp/vpldec/bin').glob('*.dll')):
                source = ps_literal(args.remote_ffmpeg.rstrip('/\\') + '/' + dll.name)
                with dll.open('rb') as f:
                    digest = hashlib.file_digest(f, 'sha256').hexdigest()
                commands.append(f"if ((Get-FileHash -LiteralPath {source}).Hash -ne '{digest}') {{ throw 'FFmpeg DLL mismatch' }}; Copy-Item -LiteralPath {source} -Destination '{remote}'")
            require(len(commands) > 1, 'matching local FFmpeg DLLs not found')
            ssh('; '.join(commands))
            files = [root / f for f in ('event.exe', 'ca.pem', 'connect.pem', 'connect.key', 'connect.json')]
            files += [HERE / (f+'.py') for f in ('check_rtc_drop_lan', 'clipboard_session', 'rtc_drop_session',
                      'clipboard_text', 'rtc_drop', 'rtc_drop_reverse', 'clipboard_filewire')]
            def upload(paths):
                sp.run(['scp', *options, *map(str, paths), args.peer+':'+remote+'/'], check=True, timeout=45)
            upload(files)
            asyncio.run(host(root, args, remote, name, upload))
        finally:
            ssh(f"$ErrorActionPreference='Stop'; Remove-Item -LiteralPath '{remote}' -Force -Recurse; if (Test-Path -LiteralPath '{remote}') {{ exit 1 }}; Write-Output 'REMOTE_SCRATCH_REMOVED'")
    require(not root.exists(), 'local scratch leaked')
    print('S72_CROSS_MACHINE_PASS; windows, sockets and scratch cleaned', flush=True)


if __name__ == '__main__':
    main()
