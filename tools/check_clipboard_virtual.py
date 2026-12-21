"""Real Windows OLE consumer helpers and private-window-station adapter test.

Run: python -B tools/check_clipboard_virtual.py [path/to/clipboard_virtual.dll]
An explicit DLL is tested as-is; without one, build in a scratch directory.
Build only: python -B tools/check_clipboard_virtual.py --build-only tools/clipboard_virtual.dll
"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from threading import Thread, get_ident
from time import monotonic
from concurrent.futures import Future

from check_clipboard_win32 import private_clipboard, api

P = C.c_void_p
U = C.c_uint32
Q = C.c_uint64
HR = C.c_int32
READ = C.WINFUNCTYPE(W.BOOL, Q, U, Q, U, P)
HGLOBAL, ISTREAM = 1, 4
REVERTED = C.c_int32(0x80030102).value
READFAULT = C.c_int32(0x8003001e).value
OLE = C.OleDLL('ole32')
OLE_RAW = C.WinDLL('ole32')
register = C.WinDLL('user32').RegisterClipboardFormatW
register.argtypes, register.restype = (W.LPCWSTR,), C.c_uint


class Format(C.Structure):
    _fields_ = [('cf', C.c_ushort), ('target', P), ('aspect', U),
                ('index', C.c_int32), ('tymed', U)]


class Medium(C.Structure):
    _fields_ = [('tymed', U), ('value', P), ('release', P)]


class Stat(C.Structure):
    _fields_ = [('name', P), ('type', U), ('size', Q), ('times', W.FILETIME * 3),
                ('mode', U), ('locks', U), ('clsid', U * 4), ('state', U), ('reserved', U)]


def method(obj, slot, result, *args):
    vtable = C.cast(obj, C.POINTER(C.POINTER(P)))[0]
    return C.WINFUNCTYPE(result, P, *args)(vtable[slot])


def ok(hr):
    assert hr >= 0, f'HRESULT 0x{hr & 0xffffffff:08x}'
    return hr


def fmt(name, index=-1, tymed=HGLOBAL):
    cf = register(name)
    assert cf
    return Format(cf, None, 1, index, tymed)


@contextmanager
def ole_consumer():
    """Yield current IDataObject on an OLE-initialized thread; release on exit."""
    obj = P()
    OLE.OleGetClipboard(C.byref(obj))
    assert obj
    try:
        yield obj
    finally:
        method(obj, 2, U)(obj)


@contextmanager
def get_medium(obj, format_):
    medium = Medium()
    ok(method(obj, 3, HR, C.POINTER(Format), C.POINTER(Medium))(
        obj, C.byref(format_), C.byref(medium)))
    try:
        assert medium.tymed & format_.tymed and medium.value
        yield medium.value
    finally:
        OLE_RAW.ReleaseStgMedium(C.byref(medium))


def descriptors(obj, clipboard):
    """Return [(filename, uint64 size), ...] without requesting FileContents."""
    with get_medium(obj, fmt('FileGroupDescriptorW')) as handle:
        ptr = clipboard.lock(handle)
        assert ptr
        try:
            length = clipboard.size(handle)
            assert length >= 4
            count = U.from_address(ptr).value
            assert 4 + count * 592 <= length
            result = []
            for index in range(count):
                item = ptr + 4 + index * 592
                flags, = struct.unpack('<I', C.string_at(item, 4))
                assert flags & 0x40
                high, low = struct.unpack('<II', C.string_at(item + 64, 8))
                result.append((C.wstring_at(item + 72, 260).split(chr(0), 1)[0],
                               (high << 32) | low))
            return result
        finally:
            clipboard.unlock(handle)


def contents(obj, index):
    """Context manager yielding the read-only IStream for index."""
    return get_medium(obj, fmt('FileContents', index, ISTREAM))


def read_stream(stream, count):
    """Return (HRESULT, bytes), including S_FALSE and partial results at EOF."""
    buf = C.create_string_buffer(count)
    got = U()
    hr = method(stream, 3, HR, P, U, C.POINTER(U))(stream, buf, count, C.byref(got))
    return hr, buf.raw[:got.value]


def seek(stream, offset, origin=0):
    pos = Q()
    hr = method(stream, 5, HR, C.c_int64, U, C.POINTER(Q))(
        stream, offset, origin, C.byref(pos))
    return hr, pos.value


def format_order(obj):
    enumerator = P()
    ok(method(obj, 8, HR, U, C.POINTER(P))(obj, 1, C.byref(enumerator)))
    try:
        item = Format()
        result = []
        while ok(method(enumerator, 3, HR, U, C.POINTER(Format), P)(
                enumerator, 1, C.byref(item), None)) == 0:
            assert not item.target
            result.append(item.cf)
        return result
    finally:
        method(enumerator, 2, U)(enumerator)


def cross_sta(dll, clipboard, verify):
    """Run an OLE consumer in another STA of the same private window station."""
    k = C.WinDLL('kernel32')
    u = C.WinDLL('user32', use_last_error=True)
    desktop = api(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)(k.GetCurrentThreadId())
    result = Future()

    def consume():
        try:
            if not api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)(desktop):
                raise C.WinError(C.get_last_error())
            OLE.OleInitialize(None)
            try:
                with ole_consumer() as obj:
                    verify(obj, clipboard)
            finally:
                OLE_RAW.OleUninitialize()
        except BaseException as exc:
            result.set_exception(exc)
        else:
            result.set_result(None)

    worker = Thread(target=consume, daemon=True)
    worker.start()
    deadline = monotonic() + 10
    while worker.is_alive() and monotonic() < deadline:
        dll.cv_pump()
        worker.join(0.005)
    assert not worker.is_alive(), 'OLE consumer timed out'
    result.result()


def load_adapter(path):
    dll = C.WinDLL(str(Path(path).resolve()))
    for name, result, args in (
        ('cv_init', HR, ()), ('cv_clear', None, ()), ('cv_pump', None, ()),
        ('cv_done', None, ()),
        ('cv_publish', HR, (U, C.POINTER(W.LPCWSTR), C.POINTER(Q), Q, READ)),
    ):
        function = getattr(dll, name)
        function.restype, function.argtypes = result, args
    return dll


def build(path):
    """Build the adapter DLL at path; never installs it."""
    compiler = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Windhawk/Compiler/bin/clang++.exe'
    compiler = os.environ.get('CXX', str(compiler))
    subprocess.run([compiler, '-target', 'x86_64-w64-mingw32', '-std=c++20',
                    '-O2', '-Wall', '-Wextra', '-Werror', '-fuse-ld=lld', '-shared',
                    '-static', str(Path(__file__).with_name('clipboard_virtual.cpp')),
                    '-o', str(path), '-lole32', '-lshell32', '-luuid', '-luser32'], check=True)


def check(dll):
    name = '\u6587\u4ef6-\U0001f680.txt'
    data = b'virtual bytes'
    calls = []

    @READ
    def read(generation, index, offset, length, out):
        calls.append((generation, index, offset, length))
        body = data[offset:offset + length]
        if len(body) != length or index != 0:
            return False
        C.memmove(out, body, length)
        return True

    with private_clipboard() as clipboard:
        ok(dll.cv_init())
        try:
            names = (W.LPCWSTR * 2)(name, 'empty.txt')
            sizes = (Q * 2)(len(data), 0)
            ok(dll.cv_publish(2, names, sizes, 7, read))
            with ole_consumer() as obj:
                assert descriptors(obj, clipboard) == [(name, len(data)), ('empty.txt', 0)]
                with contents(obj, 0) as stream:
                    assert calls == []
                    assert read_stream(stream, len(data) + 1) == (1, data)
                    assert calls == [(7, 0, 0, len(data))]
                with contents(obj, 1) as stream:
                    assert read_stream(stream, 1) == (1, b'')
                    assert len(calls) == 1
            check_streams(dll, clipboard)
            check_revoke(dll, clipboard)
        finally:
            dll.cv_done()
    print('WIN32_VIRTUAL_CLIPBOARD_PASS private station, cross-STA, metadata-only, Unicode, '
          'empty file, chunked reads, seek/stat/clone/copy, errors, ownership and revocation')


def check_streams(dll, clipboard):
    count = 262144 * 2 + 37
    data = (bytes(range(251)) * (count // 251 + 1))[:count]
    calls = []
    owner = get_ident()

    @READ
    def read(generation, index, offset, length, out):
        calls.append((get_ident(), generation, index, offset, length))
        if index != 0:
            return False
        C.memmove(out, data[offset:offset + length], length)
        return True

    # 'sparse' exercises the descriptor high word without allocating a huge file.
    sizes = (Q * 2)(len(data), (1 << 32) + 5)
    names = (W.LPCWSTR * 2)('large.bin', 'sparse.bin')
    ok(dll.cv_publish(2, names, sizes, 8, read))
    names[0], sizes[0] = 'input was copied', 0
    for invalid in ('../escape', 'file:stream', 'CoM\u00b9.txt', 'trailing.', 'x' * 256):
        assert dll.cv_publish(1, (W.LPCWSTR * 1)(invalid), (Q * 1)(1), 9, read) < 0
    assert dll.cv_publish(2, (W.LPCWSTR * 2)('A', 'a'), (Q * 2)(1, 1), 9, read) < 0
    with ole_consumer() as obj:
        for bad in (fmt('FileContents', -1, ISTREAM), fmt('FileContents', 2, ISTREAM),
                    fmt('FileContents', 0, HGLOBAL)):
            medium = Medium()
            assert method(obj, 3, HR, C.POINTER(Format), C.POINTER(Medium))(
                obj, C.byref(bad), C.byref(medium)) < 0

    def verify(obj, clipboard):
        formats = ['Hermes.RemoteControl.ClipboardText.Owner.v1',
                   'ExcludeClipboardContentFromMonitorProcessing',
                   'FileGroupDescriptorW', 'FileContents', 'Preferred DropEffect']
        assert format_order(obj) == [register(name) for name in formats]
        for name in formats[:2] + formats[-1:]:
            with get_medium(obj, fmt(name)) as handle:
                ptr = clipboard.lock(handle)
                assert ptr
                try:
                    expected = b'RTC1' if name in formats[:2] else struct.pack('<I', 1)
                    assert C.string_at(ptr, 4) == expected
                finally:
                    clipboard.unlock(handle)
        assert descriptors(obj, clipboard) == [('large.bin', len(data)), ('sparse.bin', (1 << 32) + 5)]
        with contents(obj, 0) as stream:
            meta = Stat()
            ok(method(stream, 12, HR, C.POINTER(Stat), U)(stream, C.byref(meta), 1))
            assert (meta.name, meta.type, meta.size) == (None, 2, len(data))
            assert calls == []
            assert read_stream(stream, len(data) + 1) == (1, data)
            written = U(1)
            assert method(stream, 4, HR, P, U, C.POINTER(U))(
                stream, C.create_string_buffer(b'x'), 1, C.byref(written)) < 0
            assert written.value == 0
            assert seek(stream, -37, 2) == (0, len(data) - 37)
            clone = P()
            ok(method(stream, 13, HR, C.POINTER(P))(stream, C.byref(clone)))
            try:
                assert read_stream(clone, 9) == (0, data[-37:-28])
                assert seek(stream, 0, 1) == (0, len(data) - 37)
            finally:
                method(clone, 2, U)(clone)
            target = P()
            OLE.CreateStreamOnHGlobal(None, True, C.byref(target))
            try:
                nread, nwrite = Q(), Q()
                assert method(stream, 7, HR, P, Q, C.POINTER(Q), C.POINTER(Q))(
                    stream, target, 40, C.byref(nread), C.byref(nwrite)) == 1
                assert nread.value == nwrite.value == 37
                assert seek(target, 0) == (0, 0)
                assert read_stream(target, 37) == (0, data[-37:])
            finally:
                method(target, 2, U)(target)
        with contents(obj, 1) as stream:
            assert seek(stream, -2, 2) == (0, (1 << 32) + 3)
            assert read_stream(stream, 2) == (READFAULT, b'')

    cross_sta(dll, clipboard, verify)
    assert calls[:3] == [(owner, 8, 0, 0, 262144), (owner, 8, 0, 262144, 262144),
                        (owner, 8, 0, 524288, 37)]
    assert calls[-1] == (owner, 8, 1, (1 << 32) + 3, 2)
    dll.cv_clear()


def check_revoke(dll, clipboard):
    calls = []

    @READ
    def read(*args):
        calls.append(args)
        return False

    names, sizes = (W.LPCWSTR * 1)('sample.txt'), (Q * 1)(1)
    ok(dll.cv_publish(1, names, sizes, 10, read))
    with ole_consumer() as obj, contents(obj, 0) as stream:
        ok(dll.cv_publish(1, names, sizes, 11, read))
        assert read_stream(stream, 1) == (REVERTED, b'')
    with ole_consumer() as obj, contents(obj, 0) as stream:
        dll.cv_clear()
        assert read_stream(stream, 1) == (REVERTED, b'')
        assert not clipboard.available(clipboard.file_descriptor)
    ok(dll.cv_publish(1, names, sizes, 12, read))
    with ole_consumer() as obj, contents(obj, 0) as stream:
        # A new local item revokes a held stream even before the next pump.
        assert clipboard.apply('keep local item')
        assert read_stream(stream, 1) == (REVERTED, b'')
        dll.cv_pump()
        dll.cv_clear()
        assert clipboard.available(clipboard.TEXT)
    assert calls == []


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--build-only':
        build(Path(sys.argv[2]))
    elif len(sys.argv) == 2:
        check(load_adapter(sys.argv[1]))
    elif len(sys.argv) == 1:
        scratch = Path.home() / 'AppData/Local/hermes/cache/scratch'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch, ignore_cleanup_errors=True) as temp:
            dll_path = Path(temp) / 'clipboard_virtual.dll'
            build(dll_path)
            dll = load_adapter(dll_path)
            try:
                check(dll)
            finally:
                C.WinDLL('kernel32').FreeLibrary(P(dll._handle))
    else:
        raise SystemExit(__doc__)
