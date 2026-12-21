"""Bounded V3 clipboard file bodies; the caller owns framing and generations.

Network byte order, with no native padding: FF 46, kind byte (1=offer,
2=read, 3=data), u64 generation. Offers carry u8 count then repeated
u16 UTF-8 length, name bytes, u32 size. Ranges carry u8 index and u32
byte offset, then either u32 read length or data bytes to end of body.
"""

from contextlib import ExitStack
from itertools import islice
import os
import re
import stat
import struct
from threading import Lock
import unicodedata

TAG = bytes([255, 70])
CHUNK = 262144
MAX_FILES = 32
MAX_FILE_SIZE = 2**31
MAX_NAME_CHARS = 255  # UTF-16 code units, as used by Windows.
MAX_NAME_BYTES = MAX_NAME_CHARS * 3

_HEADER = struct.Struct('!2sBQ')
_COUNT = struct.Struct('!B')
_NAME_LENGTH = struct.Struct('!H')
_SIZE = struct.Struct('!I')
_RANGE = struct.Struct('!BI')
_KINDS = {'offer': 1, 'read': 2, 'data': 3}
MAX_BODY = _HEADER.size + max(
    _COUNT.size + MAX_FILES * (_NAME_LENGTH.size + MAX_NAME_BYTES + _SIZE.size),
    _RANGE.size + CHUNK,
    _RANGE.size + _SIZE.size,
)

_RESERVED = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])', re.I)
_FORBIDDEN = set('<>:"/|?*') | {chr(92)}


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('invalid file integer')
    return value


def _name_bytes(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= MAX_NAME_CHARS
            or name.endswith(('.', ' ')) or any(
                ch in _FORBIDDEN or unicodedata.category(ch) == 'Cc' for ch in name)
            or _RESERVED.fullmatch(name.split('.', 1)[0].rstrip(' '))):
        raise ValueError('invalid file basename')
    if len(name.encode('utf-16-le')) > 2 * MAX_NAME_CHARS:
        raise ValueError('file basename too long')
    return name.encode('utf-8')


def _entry(name, size, seen):
    raw = _name_bytes(name)
    # Windows uses uppercase tables; casefold also catches multi-letter folds.
    keys = {(0, name.upper()), (1, name.casefold())}
    if not seen.isdisjoint(keys):
        raise ValueError('duplicate file basename')
    seen.update(keys)
    return raw, _integer(size, 0, MAX_FILE_SIZE)


def _range(index, offset, length):
    _integer(index, 0, MAX_FILES - 1)
    _integer(offset, 0, MAX_FILE_SIZE)
    _integer(length, 0, min(CHUNK, MAX_FILE_SIZE - offset))


def encode(message):
    """Encode a file message body including TAG, but not its outer length."""
    if (not isinstance(message, (tuple, list)) or len(message) < 2
            or not isinstance(message[0], str) or message[0] not in _KINDS):
        raise ValueError('unknown file message')
    kind, generation = message[:2]
    header = _HEADER.pack(TAG, _KINDS[kind], _integer(generation, 1, 2**64 - 1))
    if kind == 'offer':
        if len(message) != 3:
            raise ValueError('invalid offer shape')
        entries = message[2]
        if not isinstance(entries, (tuple, list)) or len(entries) > MAX_FILES:
            raise ValueError('invalid file list')
        parts, seen = [header, _COUNT.pack(len(entries))], set()
        for entry in entries:
            if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                raise ValueError('invalid file entry')
            raw, size = _entry(*entry, seen)
            parts.extend((_NAME_LENGTH.pack(len(raw)), raw, _SIZE.pack(size)))
        return b''.join(parts)
    if len(message) != 5:
        raise ValueError('invalid file range shape')
    _, _, index, offset, value = message
    if kind == 'read':
        _range(index, offset, value)
        return header + _RANGE.pack(index, offset) + _SIZE.pack(value)
    if not isinstance(value, bytes):
        raise ValueError('file data must be bytes')
    _range(index, offset, len(value))
    return header + _RANGE.pack(index, offset) + value


def decode(body):
    """Decode one bounded tagged body; malformed input raises ValueError."""
    if not isinstance(body, bytes) or not _HEADER.size <= len(body) <= MAX_BODY:
        raise ValueError('invalid file body size')
    tag, kind, generation = _HEADER.unpack_from(body)
    if tag != TAG or not generation:
        raise ValueError('invalid file header')
    pos = _HEADER.size

    def unpack(layout):
        nonlocal pos
        if pos + layout.size > len(body):
            raise ValueError('truncated file body')
        values = layout.unpack_from(body, pos)
        pos += layout.size
        return values

    if kind == _KINDS['offer']:
        count, = unpack(_COUNT)
        _integer(count, 0, MAX_FILES)
        entries, seen = [], set()
        for _ in range(count):
            n, = unpack(_NAME_LENGTH)
            if not 1 <= n <= MAX_NAME_BYTES or pos + n > len(body):
                raise ValueError('invalid file name length')
            name = body[pos:pos + n].decode('utf-8')
            pos += n
            size, = unpack(_SIZE)
            _entry(name, size, seen)
            entries.append((name, size))
        if pos != len(body):
            raise ValueError('trailing offer bytes')
        return 'offer', generation, tuple(entries)
    if kind not in (_KINDS['read'], _KINDS['data']):
        raise ValueError('unknown file message')
    index, offset = unpack(_RANGE)
    if kind == _KINDS['read']:
        length, = unpack(_SIZE)
        if pos != len(body):
            raise ValueError('trailing read bytes')
        _range(index, offset, length)
        return 'read', generation, index, offset, length
    _range(index, offset, len(body) - pos)
    return 'data', generation, index, offset, body[pos:]


_SEP = chr(92)


def _selection_path(path):
    path = os.fspath(path)
    if not isinstance(path, str):
        raise ValueError('expected a Windows path string')
    path = path.replace('/', _SEP)
    if len(path) < 4 or not re.fullmatch('[A-Za-z]:', path[:2]) or path[2] != _SEP:
        raise ValueError('expected a local absolute drive path')
    parts = path[3:].split(_SEP)
    if len(parts) > 256:
        raise ValueError('selected path is too deep')
    for part in parts:
        _name_bytes(part)
    return path[:2], parts


if os.name == 'nt':
    import ctypes as C
    from ctypes import wintypes as W
    import msvcrt

    _kernel = C.WinDLL('kernel32', use_last_error=True)

    def _api(name, result, *args):
        func = getattr(_kernel, name)
        func.restype, func.argtypes = result, args
        return func

    _drive_type = _api('GetDriveTypeW', W.UINT, W.LPCWSTR)
    _dos_device = _api('QueryDosDeviceW', W.DWORD, W.LPCWSTR, W.LPWSTR, W.DWORD)
    _volume_name = _api('GetVolumeNameForVolumeMountPointW', W.BOOL,
                        W.LPCWSTR, W.LPWSTR, W.DWORD)
    _open_handle = _api('CreateFileW', W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD,
                        C.c_void_p, W.DWORD, W.DWORD, W.HANDLE)
    _close_handle = _api('CloseHandle', W.BOOL, W.HANDLE)
    _file_type = _api('GetFileType', W.DWORD, W.HANDLE)
    _file_info = _api('GetFileInformationByHandleEx', W.BOOL,
                      W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
    _INVALID_HANDLE = C.c_void_p(-1).value


def _open_selected(selection):
    if os.name != 'nt':
        raise OSError('selected-file source requires Windows')
    drive, parts = selection
    root = drive + _SEP
    target = C.create_unicode_buffer(4096)
    if not _dos_device(drive, target, len(target)):
        raise C.WinError(C.get_last_error())
    # A substituted path can hide unchecked ancestors; do not follow it.
    device_prefix = _SEP + 'Device' + _SEP
    if (not target.value.startswith(device_prefix)
            or _SEP in target.value[len(device_prefix):]
            or _drive_type(root) not in (2, 3, 5, 6)):
        raise ValueError('selected file is not on a direct local drive')
    volume = C.create_unicode_buffer(64)
    if not _volume_name(root, volume, len(volume)):
        raise C.WinError(C.get_last_error())

    # Walk a stable volume path; pin each verified parent against rename or
    # write until the leaf is open. OPEN_REPARSE_POINT applies to the final
    # component only, hence the separate open for each ancestor.
    with ExitStack() as parents:
        prefix = volume.value.rstrip(_SEP)
        for i, part in enumerate(parts):
            directory = i < len(parts) - 1
            prefix += _SEP + part
            access = 0x20 if directory else 0x80000000  # FILE_TRAVERSE / GENERIC_READ
            share = 1 if directory else 5  # FILE_SHARE_READ; leaf also shares delete
            flags = 0x00200000 | 0x02000000  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS
            handle = _open_handle(prefix, access, share, None, 3, flags, None)
            if handle == _INVALID_HANDLE:
                raise C.WinError(C.get_last_error())
            with ExitStack() as current:
                current.callback(_close_handle, handle)
                if _file_type(handle) != 1:  # FILE_TYPE_DISK
                    raise ValueError('selected object is not a disk file or directory')
                attrs = (W.DWORD * 2)()  # FILE_ATTRIBUTE_TAG_INFO
                if not _file_info(handle, 9, attrs, C.sizeof(attrs)):
                    raise C.WinError(C.get_last_error())
                if attrs[0] & 0x400 or bool(attrs[0] & 0x10) != directory:
                    raise ValueError('unexpected directory or reparse point in selection')
                if directory:
                    parents.enter_context(current.pop_all())
                    continue

                fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
                current.pop_all()  # fd now owns the Win32 handle.
                try:
                    return os.fdopen(fd, 'rb', buffering=0)
                except BaseException:
                    os.close(fd)
                    raise


class FileOffer:
    """A snapshot of local CF_HDROP metadata backed by open read-only handles.

    Pass only paths selected by the local user, never paths from the wire.
    Close on revocation/replacement/session exit; generation checks are the
    caller's responsibility. Opening the offer does not read file contents.
    """

    def __init__(self, paths):
        paths = list(islice(paths, MAX_FILES + 1))
        if len(paths) > MAX_FILES:
            raise ValueError('too many selected files')
        selected = [_selection_path(path) for path in paths]
        seen = set()
        for _, parts in selected:
            _entry(parts[-1], 0, seen)

        self._lock = Lock()
        self._closed = False
        self._files = []
        entries = []
        with ExitStack() as opened:
            for selection in selected:
                stream = _open_selected(selection)
                opened.callback(stream.close)
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError('selected object is not a regular file')
                size = _integer(info.st_size, 0, MAX_FILE_SIZE)
                entries.append((selection[1][-1], size))
                self._files.append(stream)
            self._entries = tuple(entries)
            self._opened = opened.pop_all()

    @property
    def entries(self):
        return self._entries

    def read(self, index, offset, length):
        """Read exactly length bytes within the advertised bounds."""
        _range(index, offset, length)
        with self._lock:
            if self._closed:
                raise ValueError('file offer is closed')
            if index >= len(self._files) or offset + length > self.entries[index][1]:
                raise ValueError('read exceeds offered file bounds')
            stream = self._files[index]
            stream.seek(offset)
            data = stream.read(length)
            if len(data) != length:
                raise OSError('short read from selected file')
            return data

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._opened.close()
                self._files.clear()
