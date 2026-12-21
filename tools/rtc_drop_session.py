"""Forward file drops over auxiliary TLS, bound to a pinned V3 viewer session."""
import asyncio
from contextlib import asynccontextmanager
import ctypes as C
import os
from pathlib import Path
import secrets
import struct
import time

import clipboard_text as clip
import rtc_drop as drop
from rtc_drop import wire

MODE = b'D'
READY = b'4'
RESUME_MODE, RESUME_READY = b'J', b'j'
RETAIN_SECONDS = 20
RETRY_DELAYS = (.2, .5, 1, 2, 4)
TRANSFER_SECONDS = 600
HEADER = struct.Struct('!I')
ERRORS = (OSError, ValueError, EOFError)
NETWORK_ERRORS = (ConnectionError, EOFError, TimeoutError)


async def send(wr, value):
    body = drop.encode(value) if value[0] in ('drop', 'resume', 'result') else wire.encode(value)
    wr.write(HEADER.pack(len(body)) + body)
    await asyncio.wait_for(wr.drain(), 5)


async def receive(rd, mode):
    decoder, limit = (drop.decode, drop.MAX_BODY) if mode == 'drop' else (wire.decode, wire.MAX_BODY)
    async with asyncio.timeout(5):
        size, = HEADER.unpack(await rd.readexactly(HEADER.size))
        if not 0 < size <= limit:
            raise ValueError('oversize drop frame')
        return decoder(await rd.readexactly(size))


async def host_transfer(rd, wr, resolve, enabled):
    kind, generation, *rest = await receive(rd, 'drop')
    if kind != 'drop':
        raise ValueError('expected a drop offer')
    point, entries = rest

    async def read(index, offset, count):
        key = generation, index, offset
        if not enabled():
            raise ValueError('viewer disconnected')
        await send(wr, ('read', *key, count))
        response = await receive(rd, 'file')
        if (response[:4] != ('data', *key) or len(response[4]) != count or not enabled()):
            raise ValueError('drop data mismatch or viewer disconnected')
        return response[4]

    success = False
    try:
        async with asyncio.timeout(600):
            directory = await resolve(point) if enabled() else None
            dlog(f'drop-in point={point} entries={len(entries)} directory={directory}')
            if directory is not None and enabled():
                await drop.receive_batch(directory, entries, read)
                success = True
    except ERRORS as exc:
        dlog(f'drop-in failed {type(exc).__name__}: {exc}')
    await send(wr, ('result', generation, success))


class ResumeSlot:
    """One pending batch or terminal receipt, owned by a single viewer lease."""

    def __init__(self):
        self.offer = self.batch = self.result = self.expiry = None
        self.deadline = None

    def stop_expiry(self):
        if self.expiry is not None:
            self.expiry.cancel()
            self.expiry = None

    def finish(self, result):
        self.result = result
        batch, self.batch = self.batch, None
        if batch is not None:
            try:
                batch.close()
            except OSError as exc:
                dlog(f'drop staging cleanup failed: {exc}')

    def clear(self):
        self.stop_expiry()
        self.finish(None)
        self.offer = None
        self.deadline = None

    def retain(self):
        loop = asyncio.get_running_loop()
        self.expiry = loop.call_at(min(loop.time() + RETAIN_SECONDS, self.deadline), self.clear)


async def host_resume(rd, wr, resolve, enabled, slot):
    kind, *offer = await receive(rd, 'drop')
    generation, point, entries = offer
    if not enabled() or kind not in ('drop', 'resume'):
        raise ValueError('invalid resumable drop offer')
    if kind == 'resume':
        if slot.expiry is not None and asyncio.get_running_loop().time() >= slot.expiry.when():
            slot.clear()
        if slot.offer != offer:
            await send(wr, ('result', generation, False))
            return
        slot.stop_expiry()
    else:
        # An independent user drop replaces a suspended one; a retry must use
        # the resume opcode, never resolve the point a second time.
        if slot.offer is not None and slot.offer[0] == generation:
            raise ValueError('duplicate initial offer')
        slot.clear()
        slot.offer = offer
        slot.deadline = asyncio.get_running_loop().time() + TRANSFER_SECONDS
    try:
        async with asyncio.timeout_at(slot.deadline):
            if kind == 'drop':
                directory = await resolve(point)
                if directory is None or not enabled():
                    raise ValueError('drop destination unavailable')
                slot.batch = drop.StagedDrop(directory, entries)
            while slot.batch is not None and slot.batch.cursor is not None:
                index, offset, count = slot.batch.cursor
                if not enabled():
                    raise ValueError('viewer disconnected')
                key = generation, index, offset
                try:
                    await send(wr, ('read', *key, count))
                    response = await receive(rd, 'file')
                except NETWORK_ERRORS:
                    return  # Retain only fully written chunks on auxiliary loss.
                if response[:4] != ('data', *key) or not enabled():
                    raise ValueError('drop data mismatch or viewer disconnected')
                slot.batch.append(response[4])
            if slot.batch is not None:
                if not enabled():
                    raise ValueError('viewer disconnected')
                slot.batch.publish()
                slot.finish(True)
        await send(wr, ('result', generation, slot.result))
    except asyncio.CancelledError:
        slot.clear()
        raise
    except (OSError, ValueError) as exc:
        # A lost receipt after publish is replayed, never published twice.
        if slot.result is None:
            dlog(f'resumable drop failed {type(exc).__name__}: {exc}')
            slot.finish(False)
            await send(wr, ('result', generation, False))
    finally:
        if enabled() and slot.offer is not None:
            slot.retain()
        else:
            slot.clear()


async def controller_transfer(rd, wr, point, paths):
    # Source opening and reads stay off the clipboard/UI threads. Keep the
    # handles in scope until an in-flight disk read has finished on cancellation.
    source = wire.FileOffer(paths)
    try:
        generation = secrets.randbelow(2**64-1) + 1
        await send(wr, ('drop', generation, point, source.entries))
        async with asyncio.timeout(600):
            for index, (_, size) in enumerate(source.entries):
                for offset in range(0, size, wire.CHUNK):
                    count = min(wire.CHUNK, size-offset)
                    value = await read_request(rd)
                    if value == ('result', generation, False):
                        return False
                    if value != ('read', generation, index, offset, count):
                        raise ValueError('unexpected drop range')
                    payload = await asyncio.to_thread(source.read, index, offset, count)
                    await send(wr, ('data', generation, index, offset, payload))
            result = await receive(rd, 'drop')
            if result[:2] != ('result', generation):
                raise ValueError('drop result mismatch')
            return result[2]
    finally:
        await asyncio.to_thread(source.close)


async def read_request(rd):
    async with asyncio.timeout(5):
        size, = HEADER.unpack(await rd.readexactly(HEADER.size))
        # This leg only accepts an exact range request or a one-bit receipt.
        if size not in (wire._HEADER.size + wire._RANGE.size + wire._SIZE.size,
                        3 + drop.RESULT.size):
            raise ValueError('invalid drop request length')
        body = await rd.readexactly(size)
        return drop.decode(body) if body.startswith(drop.TAG) else wire.decode(body)


@asynccontextmanager
async def auxiliary(config, token, mode, ready):
    context = clip.tls_context(config)
    rd, wr = await asyncio.wait_for(asyncio.open_connection(config.address, config.port,
        ssl=context, server_hostname=config.server_name, ssl_handshake_timeout=5,
        ssl_shutdown_timeout=1), 6)
    try:
        clip.verify_peer(wr, config.peer_pin)
        wr.write(mode + token)
        await asyncio.wait_for(wr.drain(), 3)
        if await asyncio.wait_for(rd.readexactly(1), 4) != ready:
            raise ValueError('drop not authorized')
        yield rd, wr
    finally:
        wr.close()
        try:
            await wr.wait_closed()
        except OSError:
            pass


class ResumeSender:
    def __init__(self, source, point):
        self.source = source
        self.point = point
        self.generation = secrets.randbelow(2**64-1) + 1
        self.ranges = iter(drop.ranges(source.entries))
        self.cursor = next(self.ranges, None)
        self.last = None

    async def transfer(self, rd, wr, *, retry):
        await send(wr, ('resume' if retry else 'drop', self.generation, self.point, self.source.entries))
        first = True
        while True:
            value = await read_request(rd)
            if value[:2] == ('result', self.generation):
                if value[2] and self.cursor is not None:
                    raise ValueError('premature drop receipt')
                return value[2]
            requested = value[2:]
            if (value[:2] != ('read', self.generation)
                    or (requested != self.cursor and not (retry and first and requested == self.last))):
                raise ValueError('unexpected resumable drop range')
            first = False
            index, offset, count = requested
            try:
                payload = await asyncio.to_thread(self.source.read, index, offset, count)
            except OSError as exc:
                raise ValueError('drop source read failed') from exc
            if requested == self.cursor:
                # A failed drain may still have delivered the full chunk. On a
                # retry accept either that range or its immediate successor.
                self.last = self.cursor
                self.cursor = next(self.ranges, None)
            await send(wr, ('data', self.generation, index, offset, payload))


async def connect(config, point, paths, token):
    sender = None
    async with asyncio.timeout(TRANSFER_SECONDS):
        try:
            try:
                async with auxiliary(config, token, RESUME_MODE, RESUME_READY) as (rd, wr):
                    sender = ResumeSender(wire.FileOffer(paths), point)
                    return await sender.transfer(rd, wr, retry=False)
            except NETWORK_ERRORS as exc:
                if sender is None:
                    # Old listeners close on unknown modes. Fall back only if
                    # no offer was ever sent, never after a possible publish.
                    if not isinstance(exc, EOFError):
                        raise
                    async with auxiliary(config, token, MODE, READY) as (rd, wr):
                        return await controller_transfer(rd, wr, point, paths)
            for delay in RETRY_DELAYS:
                await asyncio.sleep(delay)
                try:
                    async with auxiliary(config, token, RESUME_MODE, RESUME_READY) as (rd, wr):
                        return await sender.transfer(rd, wr, retry=True)
                except NETWORK_ERRORS:
                    continue
            return False
        finally:
            if sender is not None:
                await asyncio.to_thread(sender.source.close)


async def watch(config, mailbox, status, token):
    async def transfer(point, paths):
        return await connect(config, point, paths, token)

    await watch_mailbox(mailbox, status, transfer)


async def watch_mailbox(mailbox, status, transfer):
    pending = mailbox / 'pending'
    tick = C.windll.kernel32.GetTickCount64
    tick.restype = C.c_uint64
    while True:
        try:
            with pending.open('rb') as stream:
                raw = stream.read(drop.MAX_MAILBOX + 1)
        except FileNotFoundError:
            await asyncio.sleep(.05)
            continue
        pending.unlink()
        try:
            point, paths = drop.parse_mailbox(raw, tick())
            success = await transfer(point, paths)
        except ERRORS:
            success = False
        status('DROP_COPIED' if success else 'DROP_REJECTED')


async def transfer_pinned(open_channel, point, paths):
    """Existing resumable drop protocol over a caller-owned session attachment."""
    source = None
    try:
        async with asyncio.timeout(TRANSFER_SECONDS):
            source = wire.FileOffer(paths)
            sender = ResumeSender(source, point)
            offered = False
            for attempt, delay in enumerate((0, *RETRY_DELAYS)):
                if delay:
                    await asyncio.sleep(delay)
                try:
                    async with open_channel() as (rd, wr):
                        offered = True
                        return await sender.transfer(rd, wr, retry=attempt != 0)
                except NETWORK_ERRORS:
                    if not offered:
                        raise
            return False
    finally:
        if source is not None:
            await asyncio.to_thread(source.close)


def physical_output_rect(output):
    from input_server import dxgi_output_rect
    set_dpi = C.windll.user32.SetThreadDpiAwarenessContext
    set_dpi.argtypes = (C.c_void_p,)
    set_dpi.restype = C.c_void_p
    previous = set_dpi(-4)
    if not previous:
        return None
    try:
        return dxgi_output_rect(output)
    finally:
        set_dpi(previous)


DLOG_ON = Path(__file__).with_name('dlog.on')
DLOG_FILE = Path(__file__).with_name('dlog.txt')


def dlog(message):
    """Host-side trace, enabled by dropping a file named dlog.on next to this module."""
    if not DLOG_ON.exists():
        return
    try:
        with DLOG_FILE.open('a', encoding='utf-8') as f:
            f.write(f'{time.time():.3f} {message}\n')
    except OSError:
        pass


async def shell_at_point(helper, point, *, args=(), limit=131072):
    output, w, h, x, y = drop.point_checked(point)
    rect = physical_output_rect(output)
    if rect is None or rect[2:] != (w, h):
        dlog(f'output rect {rect} does not match reported {w}x{h} for {point}')
        return None
    left, top = rect[:2]
    proc = await asyncio.create_subprocess_exec(os.fspath(helper), *args, str(left+x), str(top+y),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=0x08000000)
    try:
        async with asyncio.timeout(2):
            # Read to EOF, never accept a valid prefix of oversized output.
            try:
                await proc.stdout.readexactly(limit)
                dlog(f'resolve {args} at {left+x},{top+y} produced oversized output')
                return None
            except asyncio.IncompleteReadError as end:
                raw = end.partial
            code = await proc.wait()
            err = await proc.stderr.read()
            dlog(f'resolve {args} at {left+x},{top+y} rc={code} out={raw[:300]!r} err={err[:300]!r}')
            if code != 0:
                return None
        return raw if physical_output_rect(output) == rect else None
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            # Drain a paused stdout transport before waiting for process exit.
            while await proc.stdout.read(65536):
                pass
            await proc.wait()


async def resolve_on_host(helper, point):
    raw = await shell_at_point(helper, point)
    if not raw:
        return None
    path = raw.decode('utf-8').rstrip(chr(13) + chr(10))
    if not path or any(c in path for c in (chr(13), chr(10), chr(0))):
        return None
    return Path(path)
