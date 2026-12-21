"""S6.1 trial integration: clipboard lifetime follows the viewer process."""
import argparse
import asyncio
import json
import hmac
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

# Embedded Windows Python's ._pth can omit the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import clipboard_text as clip
import rtc_audio

PROBE, SYNC, READY = b'P', b'S', b'Y'
FILE_PROBE, FILE_SYNC, FILE_READY = b'F', b'V', b'3'
DROP_SYNC, DROP_TOKEN_LEN = b'W', 32
ERRORS = (OSError, ValueError, EOFError, ExceptionGroup)
STATUS_FILE = None


def status(event):
    # Fixed metadata only; never log clipboard contents.
    if STATUS_FILE:
        with STATUS_FILE.open('a', encoding='ascii') as log:
            print('S61_' + event, file=log)
    if sys.stdout is not None:
        print('S61_' + event, flush=True)


async def close(writer):
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


async def supervise(viewer, clipboard):
    sync = asyncio.create_task(clipboard)
    try:
        return await viewer
    finally:
        sync.cancel()
        result, = await asyncio.gather(sync, return_exceptions=True)
        if isinstance(result, Exception):
            status('UNAVAILABLE')


def modes(config):
    files = getattr(config, 'files', False) is True
    return (files, FILE_PROBE, FILE_SYNC, FILE_READY) if files else (files, PROBE, SYNC, READY)


async def synchronize(rd, wr, pin, images, files, win):
    if files:
        import clipboard_file_session
        await clipboard_file_session.exchange(rd, wr, pin=pin, images=images)
    else:
        await clip.exchange(rd, wr, win, expected_pin=pin, images=images)


async def listener(config):
    files, probe_mode, sync_mode, ready = modes(config)
    ctx = clip.tls_context(config)
    images = getattr(config, 'images', False) is True
    active = False
    lease = None
    drop_task = None
    audio_task = None
    audio_enabled = rtc_audio.host_enabled(config)
    helper = getattr(config, 'drop_shell', None) if files else None
    if helper:
        import rtc_drop_session as drag
        import rtc_drop_reverse as reverse
        # The controlled host must explicitly enable the pinned reverse mode.
        drop_modes = (drag.MODE, drag.RESUME_MODE, reverse.MODE)
        if getattr(config, 'drop_pinned', False) is True:
            drop_modes += (reverse.PINNED_MODE,)
    else:
        drop_modes = ()
    tasks = set()

    async def accept(rd, wr):
        nonlocal active, lease, drop_task, audio_task
        task = asyncio.current_task()
        tasks.add(task)
        owns_slot = False
        win = None
        try:
            pins = getattr(config, 'peer_pins', None)
            if pins is None:
                pin = config.peer_pin
            else:
                peer = wr.get_extra_info('peername')
                pin = pins.get(peer[0]) if peer else None
                if not pin:
                    return
            clip.verify_peer(wr, pin)
            mode = await asyncio.wait_for(rd.readexactly(1), 4)
            if audio_enabled and mode == rtc_audio.PROBE:
                wr.write(rtc_audio.PROBE_READY)
                await asyncio.wait_for(wr.drain(), 3)
                return
            if audio_enabled and mode == rtc_audio.MODE:
                live = lease
                if live is None or live[0] != pin or audio_task is not None:
                    return
                token = await asyncio.wait_for(rd.readexactly(DROP_TOKEN_LEN), 4)
                if lease is not live or audio_task is not None or not hmac.compare_digest(token, live[1]):
                    return
                audio_task = task
                wr.write(rtc_audio.READY)
                await asyncio.wait_for(wr.drain(), 3)
                await rtc_audio.until_disconnect(rd, rtc_audio.host(config, wr, lambda: lease is live))
                return
            if mode == probe_mode:
                wr.write(ready)
                await asyncio.wait_for(wr.drain(), 3)
                status('PROBE_OK')
                return
            if mode in drop_modes:
                if lease is None or lease[0] != pin or drop_task is not None:
                    return
                live_lease = lease
                token = await asyncio.wait_for(rd.readexactly(DROP_TOKEN_LEN), 4)
                if lease is not live_lease or drop_task is not None or not hmac.compare_digest(token, lease[1]):
                    return
                drop_task = task
                if mode == drag.RESUME_MODE:
                    wr.write(drag.RESUME_READY)
                    await asyncio.wait_for(wr.drain(), 3)
                    await drag.host_resume(rd, wr, lambda point: drag.resolve_on_host(helper, point),
                                           lambda: lease is live_lease, live_lease[2])
                    return
                bridge = drag if mode == drag.MODE else reverse
                wr.write(reverse.PINNED_READY if mode == reverse.PINNED_MODE else bridge.READY)
                await asyncio.wait_for(wr.drain(), 3)
                transfer = drag.host_transfer if bridge is drag else reverse.serve
                await transfer(rd, wr, lambda point: bridge.resolve_on_host(helper, point),
                               lambda: lease is live_lease)
                return
            if active or mode not in (sync_mode, DROP_SYNC if helper else sync_mode):
                return
            active = owns_slot = True
            if not files:
                win = clip.WinClipboard(images=True) if images else clip.WinClipboard()
            wr.write(ready)
            if mode == DROP_SYNC:
                lease = (pin, secrets.token_bytes(DROP_TOKEN_LEN), drag.ResumeSlot())
                wr.write(lease[1])
            await asyncio.wait_for(wr.drain(), 3)
            status('SYNC_OPEN')
            await synchronize(rd, wr, pin, images, files, win)
        except ERRORS:
            status('PEER_CLOSED')
        finally:
            if owns_slot:
                retired = lease
                lease = None
                if audio_task is not None:
                    audio_task.cancel()
                    await asyncio.gather(audio_task, return_exceptions=True)
                if drop_task is not None:
                    drop_task.cancel()
                    await asyncio.gather(drop_task, return_exceptions=True)
                if retired is not None:
                    retired[2].clear()
            if drop_task is task:
                drop_task = None
            if audio_task is task:
                audio_task = None
            try:
                await close(wr)
            finally:
                if win:
                    win.destroy(win.hwnd)
                if owns_slot:
                    active = False
                    status('SYNC_CLOSED')
                tasks.discard(task)

    async with await asyncio.start_server(accept, config.address, config.port, ssl=ctx,
                                          ssl_handshake_timeout=5, ssl_shutdown_timeout=1) as srv:
        status('LISTENING')
        try:
            await srv.serve_forever()
        finally:
            for task in list(tasks):
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def connect(config, probe=False, mailbox=None):
    files, probe_mode, sync_mode, ready = modes(config)
    ctx = clip.tls_context(config)
    images = getattr(config, 'images', False) is True
    rd, wr = await asyncio.wait_for(asyncio.open_connection(config.address, config.port, ssl=ctx,
        server_hostname=config.server_name, ssl_handshake_timeout=5, ssl_shutdown_timeout=1), 6)
    win = None
    try:
        clip.verify_peer(wr, config.peer_pin)
        wr.write(probe_mode if probe else DROP_SYNC if mailbox is not None else sync_mode)
        await asyncio.wait_for(wr.drain(), 3)
        if await asyncio.wait_for(rd.readexactly(1), 4) != ready:
            raise ValueError('unsupported clipboard trial protocol')
        if probe:
            status('PEER_READY')
            return
        if not files:
            win = clip.WinClipboard(images=True) if images else clip.WinClipboard()
        status('SYNC_CONNECTED')
        if mailbox is None:
            await synchronize(rd, wr, config.peer_pin, images, files, win)
        else:
            import rtc_drop_session as drag
            import rtc_drop_reverse as reverse
            token = await asyncio.wait_for(rd.readexactly(DROP_TOKEN_LEN), 4)
            ready_file = mailbox / 'ready'
            with ready_file.open('xb'):
                pass
            watchers = [asyncio.create_task(drag.watch(config, mailbox, status, token)),
                        asyncio.create_task(reverse.watch(config, mailbox, token))]
            if getattr(config, 'audio_player', None) and os.environ.get('RTC_AUDIO_NO_PLAY') != '1':
                watchers.append(asyncio.create_task(rtc_audio.client(config, ctx, token, clip.verify_peer, status, control=mailbox / 'audio.control')))
            try:
                await synchronize(rd, wr, config.peer_pin, images, files, win)
            finally:
                ready_file.unlink(missing_ok=True)
                for watcher in watchers:
                    watcher.cancel()
                await asyncio.gather(*watchers, return_exceptions=True)
    finally:
        try:
            await close(wr)
        finally:
            if win:
                win.destroy(win.hwnd)


async def run(config, args):
    if args.mode == 'listen':
        await listener(config)
    elif args.mode == 'probe':
        await connect(config, probe=True)
        if getattr(config, 'audio_player', None):
            if not Path(config.audio_player).is_file():
                raise ValueError('audio player missing')
            await rtc_audio.client(config, clip.tls_context(config), b'', clip.verify_peer, status, probe=True)
    else:
        async def launch(mailbox):
            env = dict(os.environ)
            env.pop('RTC_DROP_MAILBOX', None)
            env.pop('RTC_AUDIO_CONTROLS', None)
            if mailbox is not None:
                env['RTC_DROP_MAILBOX'] = str(mailbox)
                if getattr(config, 'audio_volume', None):
                    env['RTC_AUDIO_CONTROLS'] = str(mailbox / 'audio.control')
            viewer = await asyncio.create_subprocess_exec(*args.viewer, env=env)
            try:
                return await supervise(viewer.wait(), connect(config, mailbox=mailbox))
            finally:
                if viewer.returncode is None:
                    viewer.terminate()
                    await viewer.wait()
        if getattr(config, 'files', False) is True and getattr(config, 'drop', False) is True:
            with TemporaryDirectory(prefix='rtc-drop-') as name:
                return await launch(Path(name))
        return await launch(None)
    return 0


def main():
    global STATUS_FILE
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['listen', 'probe', 'view'])
    p.add_argument('config', type=Path)
    p.add_argument('viewer', nargs=argparse.REMAINDER)
    a = p.parse_args()
    if a.viewer[:1] == ['--']:
        a.viewer.pop(0)
    if (a.mode == 'view') != bool(a.viewer):
        p.error('view requires a viewer command')
    cfg = SimpleNamespace(**json.loads(a.config.read_text(encoding='utf-8')))
    for field in ('ca', 'cert', 'key'):
        setattr(cfg, field, str(a.config.parent / getattr(cfg, field)))
    cfg.mode = 'listen' if a.mode == 'listen' else 'connect'
    if a.mode == 'listen':
        STATUS_FILE = a.config.parent / 'status.log'
    if getattr(cfg, 'drop_shell', None):
        cfg.drop_shell = (a.config.parent / cfg.drop_shell).resolve()
    try:
        if getattr(cfg, 'files', False) is True and a.mode != 'view':
            from clipboard_file_session import validate_runtime
            validate_runtime()
        return asyncio.run(run(cfg, a))
    except (*ERRORS, ImportError, AttributeError) as error:
        if os.environ.get('RTC_SESSION_DIAGNOSTIC') == '1' and sys.stderr is not None:
            print(f'{type(error).__name__}: {error}', file=sys.stderr)
        status('FAILED')
        return 1


if __name__ == '__main__':
    sys.exit(main())
