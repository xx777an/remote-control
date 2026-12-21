"""Bounded input mailbox and non-overwriting destination for file drops."""
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
import os
import struct
from uuid import uuid4

import clipboard_filewire as wire

HEADER = struct.Struct('<Q7I')
U32 = struct.Struct('<I')
MAX_MAILBOX = HEADER.size + wire.MAX_FILES * (4 + 32768)
MAX_BATCH = 2**31
TAG = bytes([255, 82])
POINT = struct.Struct('!BHHHH')
RESULT = struct.Struct('!QB')
MAX_BODY = len(TAG) + 1 + POINT.size + wire.MAX_BODY


def encode(message):
    if message[0] == 'result':
        _, generation, success = message
        if type(success) is not bool or not 0 < generation < 2**64:
            raise ValueError('invalid drop result')
        return TAG + b'R' + RESULT.pack(generation, success)
    kind, generation, point, entries = message
    if kind not in ('drop', 'resume') or not entries or sum(size for _, size in entries) > MAX_BATCH:
        raise ValueError('invalid drop offer')
    return TAG + (b'D' if kind == 'drop' else b'S') + POINT.pack(*point_checked(point)) + wire.encode(('offer', generation, entries))


def decode(body):
    if not 3 < len(body) <= MAX_BODY or body[:2] != TAG:
        raise ValueError('invalid drop frame')
    if body[2:3] == b'R' and len(body) == 3 + RESULT.size:
        generation, success = RESULT.unpack_from(body, 3)
        if generation and success in (0, 1):
            return 'result', generation, bool(success)
    if body[2:3] in (b'D', b'S') and len(body) > 3 + POINT.size:
        point = point_checked(POINT.unpack_from(body, 3))
        message = wire.decode(body[3+POINT.size:])
        if message[0] == 'offer' and message[2] and sum(size for _, size in message[2]) <= MAX_BATCH:
            return ('drop' if body[2:3] == b'D' else 'resume'), message[1], point, message[2]
    raise ValueError('invalid drop frame')


def point_checked(point):
    output, w, h, x, y = point
    if not (0 <= output < 32 and 0 < w <= 16384 and 0 < h <= 16384 and 0 <= x < w and 0 <= y < h):
        raise ValueError('invalid drop point')
    return point


def parse_mailbox(data, now):
    if not HEADER.size <= len(data) <= MAX_MAILBOX:
        raise ValueError('invalid mailbox size')
    tick, magic, output, w, h, x, y, count = HEADER.unpack_from(data)
    if magic != 0x31504452 or not 0 <= now-tick <= 2500 or not 1 <= count <= wire.MAX_FILES:
        raise ValueError('invalid or stale mailbox message')
    point = point_checked((output, w, h, x, y))
    pos = HEADER.size
    paths = []
    for _ in range(count):
        if pos + 4 > len(data):
            raise ValueError('truncated path length')
        size, = U32.unpack_from(data, pos)
        pos += 4
        end = pos + 2*size
        if not 1 <= size <= 16384 or end > len(data):
            raise ValueError('invalid path length')
        path = data[pos:end].decode('utf-16-le')
        wire._selection_path(path)
        paths.append(path)
        pos = end
    if pos != len(data):
        raise ValueError('trailing mailbox bytes')
    return point, tuple(paths)


@contextmanager
def pin_directory(destination, *, with_handle=False, allow_root=False):
    # Use a stable volume GUID and inspect each component without following it.
    # Ancestors deny write/delete. The leaf denies delete, but must share write
    # so Windows can rename a staged file within it.
    path = os.fspath(destination)
    sep = chr(92)
    normalized = path.replace('/', sep).rstrip(sep)
    if normalized.startswith(sep+sep) or len(normalized) < 2 or normalized[1] != ':':
        raise ValueError('expected local drop destination')
    drive, parts = (normalized, []) if len(normalized) == 2 else wire._selection_path(normalized)
    root = drive + sep
    dos = C.create_unicode_buffer(4096)
    dev = sep + 'Device' + sep
    if (not wire._dos_device(drive, dos, len(dos)) or not dos.value.startswith(dev)
            or sep in dos.value[len(dev):] or wire._drive_type(root) not in (2, 3)):
        raise ValueError('invalid destination drive')
    volume = C.create_unicode_buffer(64)
    if not wire._volume_name(root, volume, len(volume)):
        raise C.WinError(C.get_last_error())
    name = volume.value
    with ExitStack() as pinned:
        components = parts or ([''] if with_handle and allow_root else [])
        for i, part in enumerate(components):
            name = name.rstrip(sep) + sep + part
            leaf = i == len(components) - 1
            access = (0xa0 if with_handle else 0x80) if leaf else 0x20
            handle = wire._open_handle(name, access, 3 if leaf else 1,
                                       None, 3, 0x02200000, None)
            if handle == wire._INVALID_HANDLE:
                raise C.WinError(C.get_last_error())
            pinned.callback(wire._close_handle, handle)
            attrs = (W.DWORD * 2)()
            if (wire._file_type(handle) != 1 or not wire._file_info(handle, 9, attrs, C.sizeof(attrs))
                    or attrs[0] & 0x410 != 0x10):
                raise ValueError('not a regular local directory')
        # Pathlib treats a volume GUID as a UNC root; keep it a string to avoid
        # normalizing away the native extended-length path.
        directory = name.rstrip(sep) + sep
        if with_handle:
            if not components:  # The pinned-marker path requires a real leaf pin.
                raise ValueError('cannot bind the volume root')
            yield directory, handle
        else:
            yield directory


async def receive_batch(destination, entries, read):
    if not entries or len(entries) > wire.MAX_FILES:
        raise ValueError('invalid drop file list')
    wire.encode(('offer', 1, entries))
    if sum(size for _, size in entries) > MAX_BATCH:
        raise ValueError('drop exceeds batch size limit')
    with pin_directory(destination) as directory:
        if any(os.path.lexists(directory + name) for name, _ in entries):
            raise FileExistsError('target file already exists')
        staged = []
        try:
            for index, (name, size) in enumerate(entries):
                tmp = directory + '.rtc-drop-' + uuid4().hex + '.part'
                with open(tmp, 'xb') as out:
                    staged.append((tmp, directory + name))
                    for offset in range(0, size, wire.CHUNK):
                        count = min(wire.CHUNK, size-offset)
                        data = await read(index, offset, count)
                        if len(data) != count:
                            raise OSError('incomplete drop file')
                        out.write(data)
            for tmp, dest in staged:
                os.rename(tmp, dest)  # Windows rename does not replace an existing file
        finally:
            for tmp, _ in staged:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass


def ranges(entries):
    for index, (_, size) in enumerate(entries):
        for offset in range(0, size, wire.CHUNK):
            yield index, offset, min(wire.CHUNK, size-offset)


class StagedDrop:
    """Hold the exact directory and staging objects across auxiliary TCP loss."""

    def __init__(self, destination, entries):
        from rtc_drop_reverse import _open_relative

        self.committed = False
        self.files = []
        self.pending = iter(ranges(entries))
        self.cursor = next(self.pending, None)
        self.handles = ExitStack()
        try:
            _, self.root = self.handles.enter_context(pin_directory(destination, with_handle=True, allow_root=True))
            for name, _ in entries:
                if (h := _open_relative(self.root, name, create=False)) is not None:
                    wire._close_handle(h)
                    raise FileExistsError('target file already exists')
            for name, _ in entries:
                handle = _open_relative(self.root, '.rtc-drop-' + uuid4().hex + '.part', create=True)
                self.handles.callback(wire._close_handle, handle)
                self.files.append((handle, name))
        except BaseException:
            self.close()
            raise

    def append(self, data):
        from rtc_drop_reverse import _write_file

        index, _, count = self.cursor
        if len(data) != count:
            raise ValueError('incomplete staging chunk')
        written = W.DWORD()
        if not _write_file(self.files[index][0], data, count, C.byref(written), None):
            raise C.WinError(C.get_last_error())
        if written.value != count:
            raise OSError('short staging write')
        self.cursor = next(self.pending, None)

    def publish(self):
        from rtc_drop_reverse import _rename

        if self.cursor is not None:
            raise ValueError('incomplete staging batch')
        for handle, name in self.files:
            _rename(handle, name, self.root)
        self.committed = True

    def close(self):
        from rtc_drop_reverse import _set_info

        try:
            error = None
            if not self.committed:
                remove = W.BOOL(True)
                for handle, _ in self.files:
                    if not _set_info(handle, 4, C.byref(remove), C.sizeof(remove)):
                        error = C.WinError(C.get_last_error())
            if error:
                raise error
        finally:
            self.files.clear()
            self.handles.close()
