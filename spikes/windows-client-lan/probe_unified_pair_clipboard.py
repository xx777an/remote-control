"""Test both shipped clipboard endpoints on private Win32 stations across the QA LAN."""
import asyncio
import base64
import contextlib
import ctypes as c
from ctypes import wintypes as w
import shutil
import sys
from pathlib import Path


async def worker(side):
    root = Path(__file__).resolve().parent
    sys.path[:0] = [str(root / 'features'), str(root)]
    import lan_backend as lan
    import clipboard_file_session as files
    from check_clipboard_files_lan import (A, B, image_samples, private_clipboard,
        pump_owner_window, put, read_clip, shell_call)
    from clipboard_text import api

    with private_clipboard(images=True) as win:
        get_desktop = api(c.WinDLL('user32'), 'GetThreadDesktop', w.HANDLE, w.DWORD)
        desktop = get_desktop(c.WinDLL('kernel32').GetCurrentThreadId())
        assert desktop and not win.available(win.marker)
        ready = asyncio.Event()
        stopped = asyncio.Event()
        original = files.ClipboardSTA

        class Observed(original):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                assert self.desktop == desktop
                self.ready.add_done_callback(self.signal_ready)

            def signal_ready(self, future):
                future.result()
                self.loop.call_soon_threadsafe(ready.set)

            async def close(self):
                await super().close()
                stopped.set()

        files.ClipboardSTA = Observed
        cfg = lan.load_config(root / 'device/config.json')
        assert cfg.engine is not None and cfg.clipboard and not cfg.audio and not cfg.drop
        # No viewer, screen capture or OS input here. These channels are never attached.
        cfg.engine = None
        cfg.channels = (1, 2, 3)
        backend = lan.Backend(cfg)
        runner = asyncio.create_task(backend.run())
        pump = asyncio.create_task(pump_owner_window())
        ctrl = side == 'controller'
        texts = ['QA 主控\r\n中文 🚀', 'QA 被控\r\n回程 🌏']
        texts = [s.encode('utf-16le') + bytes(2) for s in texts]
        pics = image_samples()
        outgoing, incoming = (0, 1) if ctrl else (1, 0)
        copies = (A[0], B[0])
        paste_target = root / 'verified-shell-paste'
        paste_target.mkdir()
        ole = c.OleDLL('ole32')
        initialize_ole = api(ole, 'OleInitialize', c.c_long, c.c_void_p)
        uninitialize_ole = api(ole, 'OleUninitialize', None)
        assert initialize_ole(None) >= 0

        async def wait(f):
            async with asyncio.timeout(10):
                while not f():
                    if runner.done():
                        raise RuntimeError('backend quit early') from runner.exception()
                    await asyncio.sleep(.04)

        def seed_text():
            put(win, win.TEXT, texts[outgoing])

        def seed_image():
            put(win, win.DIB if outgoing == 0 else win.DIBV5, pics[outgoing])

        def seed_files():
            name, data = copies[outgoing]
            source = root / name
            source.write_bytes(data)
            shell_call('copy', source)

        def shell_paste():
            assert api(c.WinDLL('user32'), 'SetThreadDesktop', w.BOOL, w.HANDLE)(desktop)
            assert initialize_ole(None) >= 0
            try:
                shell_call('paste', paste_target)
            finally:
                uninitialize_ole()

        try:
            await wait(ready.is_set)
            print('CLIP_STA_READY', flush=True)
            if ctrl:
                await wait((root / 'clip-start.flag').is_file)
            for name, seed, complete in (
                ('TEXT', seed_text, lambda: read_clip(win, win.TEXT, len(texts[incoming])) == texts[incoming]),
                ('IMAGE', seed_image, lambda: read_clip(win, win.DIB if incoming == 0 else win.DIBV5, len(pics[incoming])) == pics[incoming]),
                ('FILE', seed_files, lambda: win.available(win.marker) and win.available(win.file_descriptor)),
            ):
                if ctrl:
                    seed()
                await wait(complete)
                if name == 'FILE':
                    await asyncio.wait_for(asyncio.to_thread(shell_paste), 14)
                    name_on_disk, expected = copies[incoming]
                    received = paste_target / name_on_disk
                    await wait(lambda: received.is_file() and received.stat().st_size == len(expected))
                    assert received.read_bytes() == expected
                    print('CLIP_NATIVE_SHELL_PASTE', len(expected), flush=True)
                print('CLIP_READBACK_' + name, flush=True)
                if not ctrl:
                    seed()
            await wait(stopped.is_set)
            # Explorer's own local file selection may also expose a descriptor.
            # Revocation must remove the remote provider, not the fixture's local selection.
            assert not (win.available(win.marker) and win.available(win.file_descriptor)), 'remote virtual file remained after revocation'
            print('CLIP_REVOKED', flush=True)
            await asyncio.wait_for(runner, 8)
        finally:
            for task in (runner, pump):
                task.cancel()
            await asyncio.gather(runner, pump, return_exceptions=True)
            files.ClipboardSTA = original
            uninitialize_ole()


async def check(info):
    import secrets
    from clean_pair_trial import recover
    from stage_pair_trial import DEST, HOST, PEER, PEER_NAME, SSH_OPTS, ps, upload
    tools = Path(__file__).parents[2] / 'tools'
    files = [Path(__file__), *(tools / s for s in ('check_clipboard_files_lan.py', 'check_clipboard_lan.py',
              'check_clipboard_win32.py', 'clipboard_shell_fixture.dll'))]
    paths = [Path(info['local']).as_posix(), info['remote']]
    exe = [p + '/runtime/python.exe' for p in paths]
    agents = []
    seen = [set(), set()]

    async def send(i, s):
        agents[i].stdin.write((s + chr(10)).encode('ascii'))
        await agents[i].stdin.drain()

    async def expect(i, prefix):
        if any(x.startswith(prefix) for x in seen[i]):
            return
        async with asyncio.timeout(22):
            while line := await agents[i].stdout.readline():
                text = line.decode('utf-8', errors='replace').strip()
                print(('xj-f', PEER_NAME)[i], text, flush=True)
                seen[i].add(text)
                if text.startswith(prefix):
                    return
        raise AssertionError('missing worker output: ' + prefix)

    try:
        for path in files:
            shutil.copy2(path, paths[0])
        await asyncio.to_thread(upload, files, paths[1])
        for side, (path, ip, peer, key) in enumerate(zip(paths, (HOST, PEER), (PEER, HOST), ('port', 'remote_port'))):
            program = str(Path(exe[side]))
            script = (f"$f='{path}/device/config.json'; $c=Get-Content -LiteralPath $f -Raw | ConvertFrom-Json; "
                      "$c.clipboard=$true; $c | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $f -Encoding ASCII; "
                      f"New-NetFirewallRule -Name 'Hermes-Rtc-Verify-{info['tag']}' -DisplayName 'Hermes-Rtc-Verify-{info['tag']}' "
                      f"-Direction Inbound -Action Allow -Program '{program}' -Protocol TCP -LocalPort {info[key]} "
                      f"-LocalAddress '{ip}' -RemoteAddress '{peer}' -Profile Any | Out-Null")
            await asyncio.to_thread(ps, script, bool(side))
        local = [exe[0], '-B', paths[0] + '/' + Path(__file__).name, 'controller']
        body = "& '{}' -B '{}/{}' host; exit $LASTEXITCODE".format(exe[1], paths[1], Path(__file__).name)
        b64 = base64.b64encode(body.encode('utf-16-le')).decode('ascii')
        remote = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', b64]
        for cmd in (local, remote):
            agents.append(await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE,
                         stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT))
        await asyncio.gather(*(expect(side, 'READY') for side in (0, 1)))
        await send(1, f'PASSWORD {secrets.randbelow(1000000):06d}')
        await send(0, f"CONNECT {info['remote_code']} -")
        await expect(1, 'REQUEST ')
        await send(1, 'ACCEPT')
        await asyncio.gather(expect(1, 'HOST'), expect(0, 'VIEW '))
        await asyncio.gather(*(expect(side, 'CLIP_STA_READY') for side in (0, 1)))
        (Path(paths[0]) / 'clip-start.flag').touch()
        await asyncio.gather(*(expect(side, 'CLIP_READBACK_FILE') for side in (0, 1)))
        for side in (0, 1):
            assert {'CLIP_READBACK_TEXT', 'CLIP_READBACK_IMAGE', 'CLIP_READBACK_FILE'} <= seen[side]
            assert any(x.startswith('CLIP_NATIVE_SHELL_PASTE ') for x in seen[side])
        await send(0, 'END')
        await asyncio.gather(*(expect(side, 'CLIP_REVOKED') for side in (0, 1)))
        await asyncio.gather(*(send(side, 'QUIT') for side in (0, 1)))
        assert await asyncio.wait_for(asyncio.gather(*(p.wait() for p in agents)), 12) == [0, 0]
        print('QA_PRIVATE_CLIPBOARD_BOTH_DIRECTIONS_PASS', flush=True)
    finally:
        for i, p in enumerate(agents):
            if p.returncode is None:
                with contextlib.suppress(OSError, RuntimeError):
                    await send(i, 'QUIT')
                try:
                    await asyncio.wait_for(p.wait(), 5)
                except TimeoutError:
                    p.kill()
                    await p.wait()
        results = await asyncio.gather(*(asyncio.to_thread(recover, i, info) for i in (False, True)))
        for label, result in zip(('xj-f', PEER_NAME), results):
            print('QA_CLIP_CLEAN', label, result, flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] in (['host'], ['controller']):
        asyncio.run(worker(sys.argv[1]))
    else:
        from stage_pair_trial import PEER_NAME, stage
        assert PEER_NAME == '126k-47lp', 'explicit replacement peer required'
        asyncio.run(check(stage(two_way=True, unified=True)))
