"""Bounded Opus pipe for the existing pinned-TLS viewer session."""
import asyncio
import re
import subprocess
from pathlib import Path

MODE, READY, PROBE, PROBE_READY = b'A', b'8', b'Q', b'9'
PIPE = asyncio.subprocess.PIPE
QUIET = asyncio.subprocess.DEVNULL

async def spawn(*args, **kwargs):
    # CreateProcess can have succeeded before asyncio returns the child handle.
    # On close, collect that handle before unwinding the caller's cleanup.
    starting = asyncio.create_task(asyncio.create_subprocess_exec(*args, **kwargs))
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:
        try:
            child = await asyncio.shield(starting)
        except OSError:
            pass
        else:
            await stop(child)
        raise

def audio_setting(data):
    fields = data.split()
    if len(fields) != 2 or fields[0] not in (b'0', b'1') or not fields[1].isdigit() or len(fields[1]) > 3:
        return None
    value = int(fields[1])
    return (fields[0] == b'1', value) if value <= 100 else None

async def watch_controls(config, player, path, applied=None, *, default=(False, 100)):
    last = None
    while player.returncode is None:
        try:
            with path.open('rb') as f:
                desired = audio_setting(f.read(16))
        except OSError:
            desired = default
        if desired is not None and desired != last:
            proc = await spawn(config.audio_volume, str(player.pid), str(int(desired[0])), str(desired[1]), stdout=QUIET, stderr=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                if await asyncio.wait_for(proc.wait(), 2) == 0:
                    last = desired
                    if applied is not None:
                        applied(desired)
            finally:
                await stop(proc)
        await asyncio.sleep(.20 if last is not None else .5)

async def until_disconnect(reader, audio):
    tasks = (asyncio.create_task(reader.read(1)), asyncio.create_task(audio))
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

async def stop(process):
    if process is None:
        return
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.communicate()

async def host(config, writer, valid):
    capture = encoder = None
    async def pcm():
        while valid():
            block = await capture.stdout.read(4096)
            if not block:
                raise EOFError('audio capture ended')
            encoder.stdin.write(block)
            await asyncio.wait_for(encoder.stdin.drain(), 1)
    feed = None
    try:
        if not valid():
            return
        capture = await spawn(config.audio_capture, '--endpoint', stdout=PIPE, stderr=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)
        encoder = await spawn(config.audio_encoder, '-nostdin', '-v', 'error', '-probesize', '32', '-analyzeduration', '1', '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0', '-c:a', 'libopus', '-application', 'lowdelay', '-frame_duration', '10', '-b:a', '96k', '-page_duration', '10000', '-flush_packets', '1', '-f', 'opus', 'pipe:1', stdin=PIPE, stdout=PIPE, stderr=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)
        feed = asyncio.create_task(pcm())
        writer.transport.set_write_buffer_limits(high=8192, low=4096)
        output = None
        try:
            while valid():
                output = asyncio.create_task(encoder.stdout.read(4096))
                done, _ = await asyncio.wait((feed, output), return_when=asyncio.FIRST_COMPLETED)
                if feed in done:
                    feed.result()
                    return
                block = output.result()
                if not block or not valid():
                    return
                writer.write(block)
                await asyncio.wait_for(writer.drain(), 1)
        finally:
            if output:
                output.cancel()
                await asyncio.gather(output, return_exceptions=True)
    finally:
        if feed:
            feed.cancel()
            await asyncio.gather(feed, return_exceptions=True)
        await asyncio.gather(stop(capture), stop(encoder))

async def client(config, context, token, verify, status, probe=False, control=None):
    rd, wr = await asyncio.wait_for(asyncio.open_connection(config.address, config.port, ssl=context, server_hostname=config.server_name, ssl_handshake_timeout=5, ssl_shutdown_timeout=1), 6)
    try:
        verify(wr, config.peer_pin)
        wr.write(PROBE if probe else MODE + token)
        await asyncio.wait_for(wr.drain(), 3)
        if await asyncio.wait_for(rd.readexactly(1), 4) != (PROBE_READY if probe else READY):
            raise ValueError('unsupported audio protocol')
        if probe:
            status('AUDIO_PEER_READY')
            return
        await play_stream(config, rd, status, control)
    except (OSError, ValueError, EOFError):
        if probe:
            raise
        status('AUDIO_UNAVAILABLE')
    finally:
        wr.close()
        try:
            await wr.wait_closed()
        except OSError:
            pass


async def play_stream(config, reader, status, control=None):
    """Play an already authenticated stream; the caller owns the connection."""
    player = controller = None
    try:
        player = await spawn(config.audio_player, '-nodisp', '-autoexit', '-loglevel', 'error', '-probesize', '32', '-analyzeduration', '1', '-f', 'ogg', '-i', 'pipe:0', stdin=PIPE, stderr=QUIET, stdout=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)
        status('AUDIO_CONNECTED')
        if control is not None and getattr(config, 'audio_volume', None):
            controller = asyncio.create_task(watch_controls(config, player, control))
        while block := await reader.read(4096):
            player.stdin.write(block)
            await asyncio.wait_for(player.stdin.drain(), 1)
    finally:
        if controller is not None:
            controller.cancel()
            await asyncio.gather(controller, return_exceptions=True)
        await stop(player)


PCM_BLOCK = 1920  # Ten ms of 48 kHz stereo s16le; discard only complete blocks.
WINDOW_LIMIT = 8


async def route_windows(pcm, main, play):
    """Fan out one decoded stream, with an independent bounded queue per live window."""
    live = {}
    read = None
    pattern = re.compile(re.escape(main.name) + r'[.]window-[1-9][0-9]{0,9}[.]live')
    loop = asyncio.get_running_loop()

    async def worker(queue, target):
        try:
            await play(queue, target, (target != main, 100))
        except (OSError, EOFError, ValueError):
            pass  # One unavailable playback endpoint must not cancel the other sinks.

    try:
        read = asyncio.create_task(pcm.readexactly(PCM_BLOCK))
        next_scan = 0
        while True:
            now = loop.time()
            if now >= next_scan:
                try:
                    names = sorted(p for p in main.parent.glob(main.name + '.window-*.live')
                                   if pattern.fullmatch(p.name))[:WINDOW_LIMIT - 1]
                except OSError:
                    names = []
                wanted = [main, *(p.with_suffix('') for p in names)]
                for path in tuple(live):
                    if path not in wanted:
                        _, task = live.pop(path)
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                for path in wanted:
                    if path not in live:
                        queue = asyncio.Queue(maxsize=8)
                        live[path] = (queue, asyncio.create_task(worker(queue, path)))
                next_scan = now + .15
            if not read.done():
                await asyncio.wait((read,), timeout=max(0, next_scan - loop.time()))
                if not read.done():
                    continue
            try:
                block = read.result()
            except asyncio.IncompleteReadError:
                return
            read = asyncio.create_task(pcm.readexactly(PCM_BLOCK))
            for queue, task in live.values():
                if not task.done():
                    if queue.full():
                        queue.get_nowait()
                    queue.put_nowait(block)
    finally:
        jobs = [task for _, task in live.values()]
        if read is not None:
            jobs.append(read)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


async def play_pcm_window(config, queue, control, default):
    player = controller = None
    applied = asyncio.Event()
    silence = bytes(PCM_BLOCK)
    try:
        player = await spawn(config.audio_player, '-nodisp', '-autoexit', '-loglevel', 'error',
                             '-probesize', '32', '-analyzeduration', '1', '-f', 's16le',
                             '-sample_rate', '48000', '-ch_layout', 'stereo', '-i', 'pipe:0',
                             stdin=PIPE, stderr=QUIET, stdout=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)
        controller = asyncio.create_task(watch_controls(config, player, control, lambda _: applied.set(), default=default))
        while player.returncode is None:
            block = await queue.get()
            # Give SDL silence until its own Windows session acknowledges the desired gain.
            player.stdin.write(block if applied.is_set() else silence)
            await asyncio.wait_for(player.stdin.drain(), 1)
    finally:
        if controller is not None:
            controller.cancel()
            await asyncio.gather(controller, return_exceptions=True)
        await stop(player)


async def play_windows(config, reader, control):
    """One authenticated Opus attachment, one decoder, separate local playback sessions."""
    decoder = await spawn(config.audio_encoder, '-nostdin', '-v', 'error', '-probesize', '32',
                          '-analyzeduration', '1', '-f', 'ogg', '-i', 'pipe:0', '-ar', '48000',
                          '-ac', '2', '-flush_packets', '1', '-f', 's16le', 'pipe:1',
                          stdin=PIPE, stdout=PIPE, stderr=QUIET, creationflags=subprocess.CREATE_NO_WINDOW)

    async def feed():
        while block := await reader.read(4096):
            decoder.stdin.write(block)
            await asyncio.wait_for(decoder.stdin.drain(), 1)

    async def play(queue, settings, default):
        await play_pcm_window(config, queue, settings, default)

    tasks = (asyncio.create_task(feed()), asyncio.create_task(route_windows(decoder.stdout, control, play)))
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await stop(decoder)


def host_enabled(config):
    return all(Path(getattr(config, field, '')).is_file() for field in ('audio_capture', 'audio_encoder'))
