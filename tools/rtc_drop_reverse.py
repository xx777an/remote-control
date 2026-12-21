"""Session-bound reverse drag offer and bounded, on-demand range reads.

The caller must authenticate the connection and own the gesture. The host accepts
only image coordinates and resolves paths through its own Shell. The controller
must not request any bytes until its local drag has been released at a target.
After staging, publication requires a one-shot grant for the offer generation
on the same channel. The host orders that grant against lease revocation; a
received grant permits publication even if the host closes the channel, but
does not override the controller's local release and rollback checks.
"""
import asyncio
import ctypes as C
from ctypes import wintypes as W
from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
import secrets
import struct
from tempfile import TemporaryDirectory

import clipboard_text as clip
import rtc_drop as drop
from rtc_drop import wire
from rtc_drop_session import ERRORS, HEADER, dlog, receive, send, shell_at_point

# The old reverse mode did not require a commit grant. Never negotiate it.
MODE = b'G'
PINNED_MODE = b'T'
READY = b'6'
PINNED_READY = b'7'
COMMIT = struct.Struct('!cQ')
LIFETIME = 600
POLL = .025
INTENT = struct.Struct('<Q7I')
OFFER = struct.Struct('<II')
ENTRY = struct.Struct('<QI')
ID = struct.Struct('<I')
RELEASE = struct.Struct('<Iii')
RESULT = struct.Struct('<II')
PINNED_MAGIC = 0x32565244
PREPARE_MS = 5000
# Target request uses RELEASE's layout, but is not a release. The receipt is
# a different filename and layout. Nonce indexes only this live task's pin.
CANDIDATE = struct.Struct('<IQ16s')  # gesture, deadline (GetTickCount64), nonce; then UTF-8 path
RECEIPT = struct.Struct('<I16sii')  # gesture, nonce, signed screen point (never resolved)


class _IoStatus(C.Structure):
    _fields_ = [('status_or_pointer', C.c_void_p), ('information', C.c_size_t)]


class _UnicodeString(C.Structure):
    _fields_ = [('length', W.USHORT), ('max_length', W.USHORT), ('buffer', C.c_void_p)]


class _ObjectAttributes(C.Structure):
    _fields_ = [('length', W.ULONG), ('root', W.HANDLE), ('name', C.POINTER(_UnicodeString)),
                ('flags', W.ULONG), ('security', C.c_void_p), ('quality', C.c_void_p)]


if os.name == 'nt':
    _read_file = wire._api('ReadFile', W.BOOL, W.HANDLE, C.c_void_p, W.DWORD,
                           C.POINTER(W.DWORD), C.c_void_p)
    _set_info = wire._api('SetFileInformationByHandle', W.BOOL,
                          W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
    _write_file = wire._api('WriteFile', W.BOOL, W.HANDLE, C.c_void_p, W.DWORD,
                            C.POINTER(W.DWORD), C.c_void_p)
    _final_path = wire._api('GetFinalPathNameByHandleW', W.DWORD, W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD)
    _nt = C.WinDLL('ntdll')
    _nt_open = _nt.NtCreateFile
    _nt_open.argtypes = (C.POINTER(W.HANDLE), W.DWORD, C.POINTER(_ObjectAttributes), C.POINTER(_IoStatus),
                         C.c_void_p, W.ULONG, W.ULONG, W.ULONG, W.ULONG, C.c_void_p, W.ULONG)
    _nt_set = _nt.NtSetInformationFile
    _nt_set.argtypes = (W.HANDLE, C.POINTER(_IoStatus), C.c_void_p, W.ULONG, W.ULONG)
    _nt_error = _nt.RtlNtStatusToDosError
    _nt_error.argtypes = (W.LONG,)
    _nt_error.restype = W.ULONG


async def resolve_on_host(helper, point):
    # Maximum 32 Windows paths, each at most 32767 UTF-16 units, plus CRLF.
    raw = await shell_at_point(helper, point, args=('--source',),
                               limit=wire.MAX_FILES * (32767 * 3 + 2) + 1)
    if not raw or not raw.endswith(bytes([10])):
        return ()
    lines = raw.decode('utf-8').split(chr(10))[:-1]
    paths = tuple(line.removesuffix(chr(13)) for line in lines)
    if not 1 <= len(paths) <= wire.MAX_FILES or any(
            not p or chr(0) in p or chr(13) in p for p in paths):
        return ()
    return tuple(Path(p) for p in paths)


async def _read_source(source, index, offset, count, live):
    # Cancelling to_thread does not stop the disk read. Join the worker before
    # releasing the offer while still holding its handles alive.
    def read():
        return source.read(index, offset, count) if live() else b''

    task = asyncio.create_task(asyncio.to_thread(read))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


async def _point(rd):
    async with asyncio.timeout(5):
        return drop.point_checked(drop.POINT.unpack(await rd.readexactly(drop.POINT.size)))


async def _request(rd):
    # No bulk frame can arrive on the request leg.
    size, = HEADER.unpack(await rd.readexactly(HEADER.size))
    if size == COMMIT.size:
        async with asyncio.timeout(5):
            op, generation = COMMIT.unpack(await rd.readexactly(size))
        if op != b'C':
            raise ValueError('invalid reverse commit request')
        return 'commit', generation
    if size != wire._HEADER.size + wire._RANGE.size + wire._SIZE.size:
        raise ValueError('invalid reverse read size')
    async with asyncio.timeout(5):
        value = wire.decode(await rd.readexactly(size))
    if value[0] != 'read' or not value[4]:
        raise ValueError('reverse channel expects a nonempty range request')
    return value


async def serve(rd, wr, resolve, live):
    source = None
    generation = secrets.randbelow(2**64-1)+1
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LIFETIME
    try:
        async with asyncio.timeout_at(deadline):
            try:
                point = await _point(rd)
                paths = await resolve(point) if live() else ()
                dlog(f'reverse offer point={point} sources={paths}')
                if paths and live():
                    source = wire.FileOffer(paths)
                entries = source.entries if source and live() else ()
                if sum(size for _, size in entries) > drop.MAX_BATCH:
                    entries = ()
            except (OSError, ValueError):
                entries = ()
            await send(wr, ('offer', generation, entries))
            while entries:
                op, offer, *args = await _request(rd)
                if offer != generation:
                    raise ValueError('invalid reverse offer generation')
                if op == 'commit':
                    # The listener mutates its lease on this same event loop.
                    # No await between checking it and queuing the one-shot grant:
                    # this is the ordering point, not the controller's rename.
                    if loop.time() < deadline and live():
                        wr.write(HEADER.pack(COMMIT.size) + COMMIT.pack(b'G', generation))
                        await asyncio.wait_for(wr.drain(), 5)
                    return
                index, offset, count = args
                if not 0 <= index < len(entries) or offset+count > entries[index][1]:
                    raise ValueError('invalid reverse read range')
                data = await _read_source(source, index, offset, count, live) if live() else b''
                await send(wr, ('data', generation, index, offset, data if live() else b''))
                if not live():
                    return
    except (OSError, ValueError, EOFError):
        pass
    finally:
        if source:
            await asyncio.to_thread(source.close)


class RemoteOffer:
    def __init__(self, rd, wr, generation, entries):
        self.rd, self.wr = rd, wr
        self.generation, self.entries = generation, entries
        self.lock = asyncio.Lock()
        self.usable = True

    async def read(self, index, offset, count):
        if not (0 <= index < len(self.entries) and 0 <= offset and 0 < count <= wire.CHUNK
                and offset+count <= self.entries[index][1]):
            raise ValueError('invalid reverse file range')
        async with self.lock:
            if not self.usable:
                return b''
            key = self.generation, index, offset
            try:
                await send(self.wr, ('read', *key, count))
                value = await receive(self.rd, 'file')
                if value[:4] != ('data', *key) or len(value[4]) != count:
                    self.usable = False
                    return b''
                return value[4]
            except (OSError, ValueError, EOFError):
                self.usable = False
                return b''
            except asyncio.CancelledError:
                self.usable = False
                raise

    async def authorize_commit(self):
        async with self.lock:
            if not self.usable:
                return False
            # Terminal even on failure; no retry or further reads on this offer.
            self.usable = False
            try:
                async with asyncio.timeout(5):
                    self.wr.write(HEADER.pack(COMMIT.size) + COMMIT.pack(b'C', self.generation))
                    await self.wr.drain()
                    size, = HEADER.unpack(await self.rd.readexactly(HEADER.size))
                    if size != COMMIT.size:
                        return False
                    grant = await self.rd.readexactly(size)
                    return grant == COMMIT.pack(b'G', self.generation)
            except ERRORS:
                return False


async def open_offer(rd, wr, point):
    wr.write(drop.POINT.pack(*drop.point_checked(point)))
    await asyncio.wait_for(wr.drain(), 5)
    msg = await receive(rd, 'file')
    if msg[0] != 'offer' or not msg[2] or sum(size for _, size in msg[2]) > drop.MAX_BATCH:
        raise ValueError('no reverse drag offer')
    return RemoteOffer(rd, wr, *msg[1:])


def _bounded(path, size, consume=None):
    # Share delete so polling doesn't block the viewer's cancellation. For a
    # consumed record, delete the opened object, not a potentially newer path.
    handle = wire._open_handle(os.fspath(path), 0x80000000 | (0x10000 if consume else 0),
                               7, None, 3, 0x00200000, None)
    if handle == wire._INVALID_HANDLE:
        return None
    try:
        attrs = (W.DWORD * 2)()
        if (wire._file_type(handle) != 1 or not wire._file_info(handle, 9, attrs, C.sizeof(attrs))
                or attrs[0] & 0x410):
            return None
        buf = C.create_string_buffer(size)
        got = W.DWORD()
        if not _read_file(handle, buf, size, C.byref(got), None):
            return None
        raw = buf.raw[:got.value]
        if consume is not None:
            remove = W.BOOL(True)
            if not consume(raw) or not _set_info(handle, 4, C.byref(remove), C.sizeof(remove)):
                return None
        return raw
    finally:
        wire._close_handle(handle)


def _matches(raw, gesture):
    return len(raw) >= ID.size and ID.unpack_from(raw)[0] == gesture


def _publish(path, raw, current):
    # Separate staging names for offer and data, never read by the viewer.
    stage = path.with_suffix(path.suffix + '.bridge')
    try:
        stage.write_bytes(raw)
        if current():
            os.replace(stage, path)
    finally:
        stage.unlink(missing_ok=True)


async def resolve_destination(helper, x, y):
    proc = await asyncio.create_subprocess_exec(os.fspath(helper), str(x), str(y),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, creationflags=0x08000000)
    try:
        async with asyncio.timeout(2):
            try:
                await proc.stdout.readexactly(131072)
                return None
            except asyncio.IncompleteReadError as end:
                raw = end.partial
            if await proc.wait() or not raw.endswith(bytes([10])):
                return None
        path = raw[:-1].removesuffix(bytes([13])).decode('utf-8')
        if path and not any(chr(c) in path for c in (0, 10, 13)):
            return Path(path)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            while await proc.stdout.read(65536):
                pass
            await proc.wait()


def _open_relative(root, name, *, create):
    raw = name.encode('utf-16-le')
    buf = C.create_string_buffer(raw)
    text = _UnicodeString(len(raw), len(raw), C.addressof(buf))
    # OBJ_CASE_INSENSITIVE, OBJ_DONT_REPARSE; synchronous, no reparse traversal.
    attrs = _ObjectAttributes(C.sizeof(_ObjectAttributes), root, C.pointer(text), 0x1040, None, None)
    out = W.HANDLE()
    status = _nt_open(C.byref(out), 0x40110000 if create else 0x100080, C.byref(attrs),
                      C.byref(_IoStatus()), None, 0x80, 1 if create else 7,
                      2 if create else 1, 0x200020 | (0x40 if create else 0), None, 0)
    if status < 0:
        error = _nt_error(status)
        if not create and error in (2, 3):
            return None
        raise C.WinError(error)
    return out.value


def _rename(handle, path, root=None):
    encoded = path.encode('utf-16-le')

    class Rename(C.Structure):
        _fields_ = [('flags', W.DWORD), ('root', W.HANDLE), ('length', W.DWORD),
                    ('name', C.c_ubyte * (len(encoded) + 2))]

    info = Rename()
    info.root = root
    info.length = len(encoded)  # flags=0: never replace another file
    info.name[:len(encoded)] = encoded
    if root is not None:
        # The Win32 wrapper can expand a relative name against the CWD.
        status = _nt_set(handle, C.byref(_IoStatus()), C.byref(info), C.sizeof(info), 10)
        if status < 0:
            raise C.WinError(_nt_error(status))
    elif not _set_info(handle, 3, C.byref(info), C.sizeof(info)):
        raise C.WinError(C.get_last_error())


async def receive_release(mailbox, target, entries, read, live, authorize, current, *, pinned=None):
    if not entries or sum(size for _, size in entries) > drop.MAX_BATCH:
        raise ValueError('invalid reverse batch')
    wire.encode(('offer', 1, entries))

    def require_live():
        if not live():
            raise ValueError('reverse release expired')

    # Reuse the bounded receiver in session-private scratch. Stage the final
    # copies on the target volume; handles track our exact objects across rename
    # and deny competing writes/deletes until commit or rollback is finished.
    with (drop.pin_directory(target) if pinned is None else nullcontext('')) as directory:
        require_live()
        for name, _ in entries:
            if pinned is None:
                if os.path.lexists(directory + name):
                    raise FileExistsError('target file already exists')
            elif (handle := _open_relative(pinned, name, create=False)) is not None:
                wire._close_handle(handle)
                raise FileExistsError('target file already exists')

        async def checked_read(index, offset, count):
            require_live()
            result = await read(index, offset, count)
            require_live()
            return result

        with ExitStack() as handles:
            staged = []
            committed = False
            try:
                # Do not pin the mailbox as a scratch ancestor: Windows would
                # block mailbox retirement while the receiver holds it.
                with TemporaryDirectory(prefix='rtc-reverse-', dir=mailbox.parent) as staging:
                    await drop.receive_batch(staging, entries, checked_read)
                    for name, _ in entries:
                        require_live()
                        path = directory + '.rtc-reverse-' + secrets.token_hex(16) + '.part'
                        handle = (wire._open_handle(path, 0x40010000, 1, None, 1, 0x80, None)
                                  if pinned is None else _open_relative(pinned, path, create=True))
                        if handle == wire._INVALID_HANDLE:
                            raise C.WinError(C.get_last_error())
                        handles.callback(wire._close_handle, handle)
                        staged.append((handle, directory + name))
                        with open(Path(staging) / name, 'rb') as src:
                            while data := src.read(wire.CHUNK):
                                require_live()
                                written = W.DWORD()
                                if not _write_file(handle, data, len(data), C.byref(written), None):
                                    raise C.WinError(C.get_last_error())
                                if written.value != len(data):
                                    raise OSError('short reverse staging write')
                                await asyncio.sleep(0)
                require_live()
                if not await authorize():
                    raise ValueError('reverse commit not authorized')
                # Host EOF or later lease revocation cannot withdraw a valid
                # grant. Local gesture cancellation still requires rollback.
                for handle, dest in staged:
                    if not current():
                        raise ValueError('reverse release expired')
                    _rename(handle, dest, pinned)
                if not current():
                    raise ValueError('reverse release expired')
                committed = True
            finally:
                if not committed:
                    remove = W.BOOL(True)
                    failure = None
                    for handle, _ in staged:
                        if not _set_info(handle, 4, C.byref(remove), C.sizeof(remove)):
                            failure = C.WinError(C.get_last_error())
                    if failure:
                        raise failure


def _pin_candidate(target):
    stack = ExitStack()
    try:
        _, handle = stack.enter_context(drop.pin_directory(target, with_handle=True))
        buf = C.create_unicode_buffer(32768)
        size = _final_path(handle, buf, len(buf), 1)  # VOLUME_NAME_GUID, normalized
        if not 0 < size < len(buf):
            raise ValueError('no canonical destination path')
        path = buf.value
        label = path.encode('utf-8')
        if len(label) > 4096 or any(ord(ch) < 32 or ord(ch) in (0x200e, 0x200f, 0x061c)
                or 0x202a <= ord(ch) <= 0x202e or 0x2066 <= ord(ch) <= 0x2069 for ch in path):
            raise ValueError('destination cannot be displayed safely')
        return stack.pop_all(), handle, label
    finally:
        stack.close()


async def _pinned_release(mailbox, helper, gesture, when, tick, rd, offer, current):
    request = mailbox / 'reverse.target'
    marker = mailbox / 'reverse.candidate'
    release = mailbox / 'reverse.receipt'
    deadline = when + PREPARE_MS

    def preparing():
        return current() and offer.usable and not rd.at_eof() and tick() < deadline

    try:
        while preparing():
            raw = _bounded(request, RELEASE.size + 1)
            if raw and _matches(raw, gesture):
                break
            await asyncio.sleep(POLL)
        else:
            return
        if len(raw) != RELEASE.size:
            return
        _, x, y = RELEASE.unpack(raw)
        async with asyncio.timeout(max(0, (deadline - tick()) / 1000)):
            target = await resolve_destination(helper, x, y)
            if target is None or not preparing():
                return
            # A timed-out/cancelled file open may finish in the worker. The
            # completion callback then owns (and closes) its unused pin.
            worker = asyncio.get_running_loop().run_in_executor(None, _pin_candidate, target)
            try:
                pin, directory, label = await asyncio.shield(worker)
            except asyncio.CancelledError:
                def close_late(done):
                    if not done.cancelled() and done.exception() is None:
                        done.result()[0].close()
                worker.add_done_callback(close_late)
                raise
        with pin:
            nonce = secrets.token_bytes(16)
            record = CANDIDATE.pack(gesture, deadline, nonce) + label
            _publish(marker, record, preparing)
            while preparing():
                message = _bounded(release, RECEIPT.size + 1)
                if message and _matches(message, gesture):
                    break
                await asyncio.sleep(POLL)
            else:
                return
            if len(message) != RECEIPT.size or RECEIPT.unpack(message)[1] != nonce:
                return

            def same_receipt():
                return current() and _bounded(release, RECEIPT.size + 1) == message

            def live():
                return same_receipt() and offer.usable and not rd.at_eof()

            success = False
            try:
                await receive_release(mailbox, None, offer.entries, offer.read, live,
                                      offer.authorize_commit, same_receipt, pinned=directory)
                success = True
            except ERRORS:
                pass
            _publish(mailbox / 'reverse.result', RESULT.pack(gesture, success), same_receipt)
    finally:
        _bounded(marker, ID.size, lambda data: _matches(data, gesture))


async def _gesture(config, mailbox, token, raw, tick):
    intent = mailbox / 'reverse.intent'
    offer_file = mailbox / 'reverse.offer'
    release_file = mailbox / 'reverse.drop'
    result_file = mailbox / 'reverse.result'
    ready_file = mailbox / 'ready'
    if len(raw) != INTENT.size:
        return
    when, magic, gesture, *point = INTENT.unpack(raw)
    pinned = magic == PINNED_MAGIC
    if magic not in (0x31565244, PINNED_MAGIC) or not gesture:
        return

    def current():
        return (_bounded(ready_file, 1) == b'' and tick() - when < LIFETIME * 1000
                and _bounded(intent, INTENT.size + 1) == raw)

    writer = offer = None
    try:
        async with asyncio.timeout(LIFETIME):
            if not current() or not 0 <= tick()-when <= 2500:
                raise ValueError('stale reverse intent')
            helper = getattr(config, 'drop_shell', None)
            if not helper:
                raise ValueError('no controller destination resolver')
            point = drop.point_checked(tuple(point))
            context = clip.tls_context(config)
            rd, writer = await asyncio.wait_for(asyncio.open_connection(config.address, config.port,
                ssl=context, server_hostname=config.server_name, ssl_handshake_timeout=5,
                ssl_shutdown_timeout=1), 6)
            clip.verify_peer(writer, config.peer_pin)
            writer.write((PINNED_MODE if pinned else MODE) + token)
            await asyncio.wait_for(writer.drain(), 3)
            ready = PINNED_READY if pinned else READY
            if await asyncio.wait_for(rd.readexactly(1), 4) != ready or not current():
                raise ValueError('reverse drag not authorized')
            offer = await open_offer(rd, writer, point)
            body = bytearray(OFFER.pack(gesture, len(offer.entries)))
            for name, size in offer.entries:
                name = name.encode('utf-8')
                body += ENTRY.pack(size, len(name)) + name
            _publish(offer_file, body, current)

            if pinned:
                await _pinned_release(mailbox, helper, gesture, when, tick, rd, offer, current)
                return

            while current() and not rd.at_eof():
                message = _bounded(release_file, RELEASE.size + 1)
                if message is None or not _matches(message, gesture):
                    await asyncio.sleep(POLL)
                    continue
                def same_release():
                    return current() and _bounded(release_file, RELEASE.size + 1) == message

                def live():
                    return same_release() and offer.usable and not rd.at_eof()

                success = False
                try:
                    if len(message) == RELEASE.size and live():
                        _, x, y = RELEASE.unpack(message)
                        target = await resolve_destination(helper, x, y)
                        if target is not None and live():
                            await receive_release(mailbox, target, offer.entries, offer.read, live,
                                                  offer.authorize_commit, same_release)
                            success = True
                except ERRORS:
                    pass
                _publish(result_file, RESULT.pack(gesture, success), same_release)
                return
            if rd.at_eof():
                _publish(result_file, RESULT.pack(gesture, False), current)
    except ERRORS:
        # Never overwrite an offer already delivered with a rejection.
        if offer is None:
            _publish(offer_file, OFFER.pack(gesture, 0), current)
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


async def watch(config, mailbox, token):
    tick = C.windll.kernel32.GetTickCount64
    tick.restype = C.c_uint64
    intent = mailbox / 'reverse.intent'
    raw = task = None

    async def retire():
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if len(raw) == INTENT.size:
            gesture = INTENT.unpack(raw)[2]
            for name in ('reverse.offer', 'reverse.result'):
                _bounded(mailbox / name, ID.size, lambda body: _matches(body, gesture))

    try:
        while True:
            next_raw = _bounded(intent, INTENT.size + 1)
            if next_raw != raw:
                await retire()
                raw = next_raw
                task = (asyncio.create_task(_gesture(config, mailbox, token, raw, tick))
                        if raw is not None else None)
            await asyncio.sleep(POLL)
    finally:
        await retire()
