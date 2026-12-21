"""Reverse mailbox -> pinned cross-machine TLS -> real Explorer on both hosts.

Synthesizes mailbox intent/release, never mouse events or clipboard data.
See check_rtc_drop_lan.py for forward (native WndProc) coverage.
"""
import argparse
import asyncio
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile
from uuid import uuid4
from unittest.mock import patch

# AI9's embeddable interpreter omits the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_rtc_drop_lan import (SCRATCH, HERE, PAYLOAD, config, explorer,
    lease_only, ps_literal, require, trust)
import clipboard_session as session
import rtc_drop_reverse as reverse


async def wait_file(path):
    async with asyncio.timeout(8):
        while not path.is_file():
            await asyncio.sleep(.025)
    return path.read_bytes()


def publish(path, data):
    stage = path.with_suffix('.fixture')
    stage.write_bytes(data)
    stage.replace(path)


async def controller(root, port, expected, host, name):
    require(socket.gethostname().casefold() == expected.casefold() != host.casefold(), 'wrong controller')
    cfg = config(root, 'connect')
    cfg.port = port
    cfg.drop_shell = root / 'resolve.exe'
    source_point = json.loads((root/'source.json').read_text(encoding='ascii'))
    box = root/'mailbox'
    box.mkdir()
    with explorer(root, name) as (dest, child, points):
        from input_server import dxgi_output_rect
        real_resolve = reverse.resolve_destination
        seen = []
        async def allowlisted(helper, x, y):
            actual = await real_resolve(helper, x, y)
            seen.append(actual)
            return actual if actual in (dest, child) else None
        tick = ctypes.windll.kernel32.GetTickCount64
        tick.restype = ctypes.c_uint64
        with patch.object(session, 'synchronize', lease_only), patch.object(reverse, 'resolve_destination', allowlisted):
            task = asyncio.create_task(session.connect(cfg, mailbox=box))
            try:
                await wait_file(box/'ready')
                for gesture, case in enumerate(('file', 'blank', 'child', 'child'), 1):
                    output, w, h, x, y = points[case]
                    l, t, actual_w, actual_h = dxgi_output_rect(output)
                    require((w, h) == (actual_w, actual_h), 'controller layout changed')
                    publish(box/'reverse.intent', reverse.INTENT.pack(tick(), 0x31565244, gesture, *source_point))
                    offer = await wait_file(box/'reverse.offer')
                    require(offer == reverse.OFFER.pack(gesture, 1) + reverse.ENTRY.pack(len(PAYLOAD), 8) + b'File.txt', offer)
                    # First release is deliberately stale. Neither it nor the offer may publish.
                    if gesture == 1:
                        publish(box/'reverse.drop', reverse.RELEASE.pack(99, l+x, t+y))
                        await asyncio.sleep(.25)
                        require(seen == [] and not (box/'reverse.result').exists(), 'stale release handled')
                    target = child if case == 'child' else dest
                    # The base fixture already has File.txt. Use it to verify no overwrite,
                    # then remove just that fixture sentinel before the positive blank-area case.
                    if gesture == 2:
                        require((dest/'File.txt').read_bytes() == b'fixture only', 'file icon modified')
                        (dest/'File.txt').unlink()
                    publish(box/'reverse.drop', reverse.RELEASE.pack(gesture, l+x, t+y))
                    good = gesture in (2, 3)
                    require(await wait_file(box/'reverse.result') == reverse.RESULT.pack(gesture, good), case)
                    if good:
                        require((target/'File.txt').read_bytes() == PAYLOAD, case + ' bytes')
                    for file in ('reverse.intent', 'reverse.drop', 'reverse.offer', 'reverse.result'):
                        (box/file).unlink(missing_ok=True)
                    await asyncio.sleep(.1)
                require(seen == [None, dest, child, child], seen)
                require({p.name for p in dest.iterdir()} == {child.name, 'File.txt', 'Junction'} and
                        {p.name for p in child.iterdir()} == {'File.txt'}, 'unexpected destination writes')
                require((child/'File.txt').read_bytes() == (dest/'File.txt').read_bytes() == PAYLOAD,
                        'published contents or conflict changed bytes')
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                require(not list(box.iterdir()), 'controller mailbox leaked')
    print('REVERSE_CONTROLLER_PASS', socket.gethostname(), len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest(),
          'file icon and stale release rejected; blank + child exact; no overwrite', flush=True)


async def host(root, args, remote, name, upload):
    with explorer(root, name + '-source') as (source, _, points):
        src = source/'File.txt'
        src.write_bytes(PAYLOAD)
        (root/'source.json').write_text(json.dumps(points['file']), encoding='ascii')
        await asyncio.to_thread(upload, [root/'source.json'])
        cfg = config(root, 'listen')
        cfg.drop_shell = root/'resolve.exe'
        seen, reads = [], []
        real_resolve, real_start, real_read = reverse.resolve_on_host, asyncio.start_server, reverse.wire.FileOffer.read
        ready = asyncio.get_running_loop().create_future()
        async def start(*a, **kw):
            listener = await real_start(*a, **kw)
            ready.set_result(listener.sockets[0].getsockname()[1])
            return listener
        async def resolve(helper, point):
            paths = await real_resolve(helper, point)
            seen.append((point, paths, len(reads)))
            return paths if paths == (src,) else ()
        def read(offer, index, offset, count):
            reads.append((index, offset, count))
            return real_read(offer, index, offset, count)
        with patch.object(asyncio, 'start_server', start), patch.object(session, 'synchronize', lease_only), \
                patch.object(reverse, 'resolve_on_host', resolve), patch.object(reverse.wire.FileOffer, 'read', read):
            task = asyncio.create_task(session.listener(cfg))
            try:
                port = await asyncio.wait_for(ready, 5)
                fields = [str(port), args.controller, socket.gethostname(), name + '-target']
                cmd = (f'& {ps_literal(remote+"/reverse_lan_task.ps1")} '
                       f'{ps_literal(remote)} {ps_literal(args.python)} ' + ' '.join(map(ps_literal, fields)))
                await asyncio.to_thread(args.ssh, cmd, '-o', 'ExitOnForwardFailure=yes', '-R', f'127.0.0.1:{port}:127.0.0.1:{port}')
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        with socket.socket() as sock:
            sock.settimeout(1)
            require(sock.connect_ex(('127.0.0.1', port)) != 0, 'host port still open')
        await asyncio.to_thread(args.ssh, f"if (netstat -ano -p tcp | Select-String '127[.]0[.]0[.]1:{port} +0[.]0[.]0[.]0:0') {{ exit 1 }}; Write-Output 'TUNNEL_CLOSED'")
        ranges = [(0, i, min(reverse.wire.CHUNK, len(PAYLOAD)-i)) for i in range(0, len(PAYLOAD), reverse.wire.CHUNK)]
        require(reads == ranges * 2, reads)
        require(seen == [(points['file'], (src,), n) for n in (0, 0, len(ranges), 2*len(ranges))], seen)
        require(src.read_bytes() == PAYLOAD, 'source changed')
        print('REVERSE_HOST_PASS', socket.gethostname(), 'source retained; body read only for two successful drops', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker', nargs=5, help=argparse.SUPPRESS)
    for name in ('peer', 'identity', 'controller', 'python'):
        p.add_argument('--'+name, required='--worker' not in sys.argv)
    args = p.parse_args()
    if args.worker:
        root, port, expected, host_name, name = args.worker
        return asyncio.run(controller(Path(root), int(port), expected, host_name, name))
    opts = ['-i', args.identity, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes']
    def ssh(script, *extra, **kw):
        cmd = base64.b64encode(("$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; " + script).encode('utf-16-le')).decode('ascii')
        return sp.run(['ssh', *opts, *extra, args.peer, 'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand '+cmd], check=True, timeout=75, **kw)
    args.ssh = ssh
    peer = ssh('[Console]::WriteLine($env:COMPUTERNAME)', capture_output=True).stdout.decode().strip()
    require(peer.casefold() == args.controller.casefold() != socket.gethostname().casefold(), 'wrong SSH host')
    name = 's72-reverse-' + uuid4().hex
    remote = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/' + name
    with tempfile.TemporaryDirectory(prefix=name+'-', dir=SCRATCH) as tmp:
        root = Path(tmp)
        clang = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
        for src, out in [('rtc_drop_shell.cpp', 'resolve.exe'), ('check_rtc_drop_shell_points.cpp', 'points.exe')]:
            sp.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
                    '-municode', '-static', '-O2', str(HERE/src), '-o', str(root/out),
                    '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi'], check=True, timeout=90)
        trust(root)
        ssh(f"New-Item -ItemType Directory -Force (Split-Path '{remote}') | Out-Null; New-Item -ItemType Directory '{remote}' | Out-Null")
        def upload(paths):
            sp.run(['scp', *opts, *map(str, paths), args.peer+':'+remote+'/'], check=True, timeout=45)
        try:
            upload([root/f for f in ('resolve.exe', 'points.exe', 'ca.pem', 'connect.pem', 'connect.key', 'connect.json')] +
                   [HERE/(f+'.py') for f in ('check_rtc_reverse_lan', 'check_rtc_drop_lan', 'check_rtc_drop_shell',
                    'clipboard_session', 'clipboard_text', 'clipboard_filewire', 'rtc_drop', 'rtc_drop_session',
                    'rtc_drop_reverse', 'input_server')] + [HERE/'reverse_lan_task.ps1'])
            asyncio.run(host(root, args, remote, name, upload))
        finally:
            ssh(f"Remove-Item -LiteralPath '{remote}' -Force -Recurse; if (Test-Path -LiteralPath '{remote}') {{ exit 1 }}; Write-Output 'REMOTE_SCRATCH_REMOVED'")
    require(not root.exists(), 'local scratch leaked')
    print('S72_REVERSE_CROSS_MACHINE_PASS; isolated Shell windows, task, sockets and scratch cleaned', flush=True)


if __name__ == '__main__':
    main()
