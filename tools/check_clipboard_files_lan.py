"""Cross-machine CF_HDROP -> OLE file stream on private clipboards only."""
import asyncio
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
from time import perf_counter
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import clipboard_text as clip
import clipboard_file_session as files
from check_clipboard_win32 import private_clipboard
from check_clipboard_lan import image_samples


class Format(C.Structure):
    _fields_ = [('format', W.WORD), ('target', C.c_void_p), ('aspect', W.DWORD),
                ('index', W.LONG), ('medium', W.DWORD)]


class Medium(C.Structure):
    _fields_ = [('kind', W.DWORD), ('value', C.c_void_p), ('owner', C.c_void_p)]


def method(obj, slot, result, *args):
    table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(result, C.c_void_p, *args)(table[slot])


def read_ole(desktop, expected, contents):
    u = C.WinDLL('user32', use_last_error=True)
    assert clip.api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)(desktop)
    register = clip.api(u, 'RegisterClipboardFormatW', W.UINT, W.LPCWSTR)
    ole = C.OleDLL('ole32')
    release = clip.api(ole, 'ReleaseStgMedium', None, C.POINTER(Medium))
    ole.OleInitialize(None)
    try:
        obj = C.c_void_p()
        ole.OleGetClipboard(C.byref(obj))
        try:
            get = method(obj, 3, C.c_long, C.POINTER(Format), C.POINTER(Medium))
            desc = Format(register('FileGroupDescriptorW'), None, 1, -1, 1)
            medium = Medium()
            assert get(obj, C.byref(desc), C.byref(medium)) == 0
            try:
                k = C.WinDLL('kernel32')
                ptr = clip.api(k, 'GlobalLock', C.c_void_p, W.HANDLE)(medium.value)
                assert ptr
                try:
                    count, = struct.unpack('<I', C.string_at(ptr, 4))
                    assert count == len(expected)
                    for i, (name, data) in enumerate(expected):
                        address = ptr + 4 + i * 592
                        hi, lo = struct.unpack('<II', C.string_at(address + 64, 8))
                        assert (hi << 32) | lo == len(data)
                        assert C.wstring_at(address + 72) == name
                finally:
                    clip.api(k, 'GlobalUnlock', W.BOOL, W.HANDLE)(medium.value)
            finally:
                release(C.byref(medium))
            if contents:
                for i, (_, data) in enumerate(expected):
                    fmt = Format(register('FileContents'), None, 1, i, 4)
                    medium = Medium()
                    hr = get(obj, C.byref(fmt), C.byref(medium))
                    assert hr == 0, f'IDataObject GetData: {hr & 0xffffffff:#x}'
                    try:
                        stream = medium.value
                        read = method(stream, 3, C.c_long, C.c_void_p, W.ULONG, C.POINTER(W.ULONG))
                        buf = C.create_string_buffer(330001)
                        actual = bytearray()
                        while True:
                            size = W.ULONG()
                            hr = read(stream, buf, len(buf), C.byref(size))
                            assert hr in (0, 1), f'IStream Read: {hr & 0xffffffff:#x}'
                            actual += buf.raw[:size.value]
                            if hr == 1 or not size.value:
                                break
                        assert actual == data
                    finally:
                        release(C.byref(medium))
        finally:
            method(obj, 2, W.ULONG)(obj)
    finally:
        clip.api(ole, 'OleUninitialize', None)()


def put(win, fmt, payload):
    assert win.open(win.hwnd)
    try:
        assert win.empty()
        assert win.put(fmt, win._memory(payload))
    finally:
        win.close()


def select(win, folder, items):
    paths = []
    for name, data in items:
        path = folder / name
        path.write_bytes(data)
        paths.append(str(path))
    body = (chr(0).join(paths) + chr(0) * 2).encode('utf-16-le')
    put(win, win.FILES, struct.pack('<IiiII', 20, 0, 0, 0, 1) + body)


A = [('主控-🚀.bin', bytes(range(251)) * 3000), ('空.txt', b'')]
B = [('被控-回程.bin', bytes(range(239, -1, -1)) * 3001)]
TEXT = 'S6.3 文本回归 🚀'
IMAGE = image_samples()[0]
BENCH = '--bench' in sys.argv
SHELL = BENCH or '--shell' in sys.argv
if BENCH:
    A = [('bench-a.bin', bytes(range(256)) * (32 * 4096))]
    B = [('bench-b.bin', bytes(reversed(range(256))) * (32 * 4096))]


def shell_call(action, path):
    dll = C.WinDLL(str(Path(__file__).with_name('clipboard_shell_fixture.dll')))
    hr = clip.api(dll, 'fixture_' + action, C.c_long, W.LPCWSTR)(str(path))
    assert hr == 0, f'Shell {action} failed: {hr & 0xffffffff:#x}'


def seed(win, folder, items):
    if not SHELL:
        return select(win, folder, items)
    name, data = items[0]
    path = folder / name
    path.write_bytes(data)
    shell_call('copy', path)


async def until(predicate, task):
    async with asyncio.timeout(8):
        while not predicate():
            if task.done():
                task.result()
                raise RuntimeError('clipboard session ended early')
            await asyncio.sleep(.04)


async def pump_owner_window():
    # A real Explorer owner pumps messages. EmptyClipboard notifies the previous
    # owner synchronously, including when that owner is in this fixture process.
    user = C.WinDLL('user32')
    peek = clip.api(user, 'PeekMessageW', W.BOOL, C.POINTER(W.MSG), W.HWND,
                    W.UINT, W.UINT, W.UINT)
    dispatch = clip.api(user, 'DispatchMessageW', C.c_ssize_t, C.POINTER(W.MSG))
    message = W.MSG()
    while True:
        for _ in range(64):
            if not peek(C.byref(message), None, 0, 0, 1):
                break
            dispatch(C.byref(message))
        await asyncio.sleep(.01)


async def file_readback(win, desktop, expected, task, reads, folder):
    await until(lambda: win.available(win.marker) and win.available(win.file_descriptor), task)
    await asyncio.to_thread(read_ole, desktop, expected, False)
    assert not reads, 'descriptor lookup must not read file bytes'
    assert win.available(win.marker)
    if SHELL:
        dest = folder / 'paste-target'
        dest.mkdir()
        def paste():
            ole = C.OleDLL('ole32')
            u = C.WinDLL('user32')
            assert clip.api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)(desktop)
            ole.OleInitialize(None)
            try:
                shell_call('paste', dest)
            finally:
                clip.api(ole, 'OleUninitialize', None)()
        start = perf_counter()
        await asyncio.wait_for(asyncio.to_thread(paste), 12)
        for name, data in expected:
            path = dest / name
            await until(lambda: path.is_file() and path.stat().st_size == len(data), task)
            assert path.read_bytes() == data
        if BENCH:
            elapsed = perf_counter() - start
            size = sum(len(data) for _, data in expected)
            print(f'{socket.gethostname()} SHELL_BENCH seconds={elapsed:.3f} MiB/s={size / 1048576 / elapsed:.2f} ranges={len(reads)} max_range={max(reads)}', flush=True)
    else:
        await asyncio.to_thread(read_ole, desktop, expected, True)
    assert reads and all(0 < n <= files.wire.CHUNK for n in reads)
    print(f'{socket.gethostname()} FILE_PRIVATE_WIN32_PASS files={len(expected)} '
          f'bytes={sum(len(b) for _, b in expected)} ranges={len(reads)} LAZY_METADATA_PASS', flush=True)


def read_clip(win, fmt, size):
    if not win.available(win.marker) or not win.open(win.hwnd):
        return None
    try:
        value = win.get(fmt)
        ptr = win.lock(value) if value and win.size(value) >= size else None
        if ptr:
            try:
                return C.string_at(ptr, size)
            finally:
                win.unlock(value)
    finally:
        win.close()


async def scenario(win, folder, rd, wr, pin, controller):
    k, u = C.WinDLL('kernel32'), C.WinDLL('user32')
    desktop = clip.api(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)(k.GetCurrentThreadId())
    synced = asyncio.Event()
    # The STA starts only once peer verification and version exchange have finished.
    old = files.ClipboardSTA
    old_channel = files.FileChannel
    reads = []
    class ObservedChannel(old_channel):
        async def send(self, value=None, *, file=False):
            if file and value[0] == 'read':
                reads.append(value[-1])
            await super().send(value, file=file)

    class ObservedSTA(old):
        def __init__(self, *args):
            super().__init__(*args)
            def on_ready(_):
                self.loop.call_soon_threadsafe(synced.set)
            self.ready.add_done_callback(on_ready)

    files.ClipboardSTA = ObservedSTA
    files.FileChannel = ObservedChannel
    pump = asyncio.create_task(pump_owner_window())
    task = asyncio.create_task(files.exchange(rd, wr, pin=pin))
    ole = C.OleDLL('ole32')
    if SHELL:
        ole.OleInitialize(None)
    outgoing, incoming = (A, B) if controller else (B, A)
    if SHELL:
        outgoing, incoming = outgoing[:1], incoming[:1]
    try:
        await until(synced.is_set, task)
        # Both peers mark readiness over the still untouched clipboard by using a
        # copy from controller to which the host replies after its readback.
        if controller:
            await asyncio.sleep(.25)
            seed(win, folder, outgoing)
            await file_readback(win, desktop, incoming, task, reads, folder)
            put(win, win.TEXT, TEXT.encode('utf-16-le') + bytes(2))
            await until(lambda: read_clip(win, win.DIB, len(IMAGE)) == IMAGE, task)
            print('V3_IMAGE_PASS', flush=True)
        else:
            await file_readback(win, desktop, incoming, task, reads, folder)
            seed(win, folder, outgoing)
            expected = TEXT.encode('utf-16-le') + bytes(2)
            await until(lambda: read_clip(win, win.TEXT, len(expected)) == expected, task)
            print('V3_TEXT_PASS', flush=True)
            put(win, win.DIB, IMAGE)
            async with asyncio.timeout(8):
                await task
    finally:
        files.ClipboardSTA = old
        files.FileChannel = old_channel
        task.cancel()
        outcome, = await asyncio.gather(task, return_exceptions=True)
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        if SHELL:
            clip.api(ole, 'OleUninitialize', None)()
        if isinstance(outcome, Exception):
            raise outcome
    assert not win.available(win.file_descriptor), 'stale virtual clipboard after disconnect'


async def peer(port, pin, root):
    cfg = SimpleNamespace(mode='connect', ca=str(root/'ca.pem'), cert=str(root/'connect.pem'),
                          key=str(root/'connect.key'))
    with private_clipboard(images=True) as win, TemporaryDirectory(dir=root) as folder:
        rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=clip.tls_context(cfg),
                                                server_hostname='clip.test', ssl_shutdown_timeout=1)
        await scenario(win, Path(folder), rd, wr, pin, True)


async def host():
    from test_clipboard_text import Trust
    options = ['-i', str(Path.home()/'.ssh/id_ed25519_147'), '-o', 'BatchMode=yes',
               '-o', 'ConnectTimeout=5']
    target = 'Administrator@192.168.6.3'
    ssh = ['ssh', *options, target]
    root = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rtc-s63-' + uuid4().hex
    native = root.replace('/', chr(92))
    created = False
    Trust.setUpClass()
    try:
        cfg, pins = Trust.configs, Trust.pins
        sp.run([*ssh, 'mkdir '+native], check=True, timeout=8)
        created = True
        here = Path(__file__).resolve().parent
        names = ('check_clipboard_files_lan.py', 'check_clipboard_lan.py', 'check_clipboard_win32.py',
                 'clipboard_text.py', 'clipboard_filewire.py', 'clipboard_file_session.py', 'clipboard_virtual.dll')
        if SHELL:
            names += ('clipboard_shell_fixture.dll',)
        assets = [*(here/name for name in names), cfg['connect'].ca, cfg['connect'].cert, cfg['connect'].key]
        sp.run(['scp', *options, *map(str, assets), target+':'+root+'/'], check=True, timeout=20)
        with private_clipboard(images=True) as win, TemporaryDirectory() as folder:
            done = asyncio.get_running_loop().create_future()
            async def accept(rd, wr):
                try:
                    await scenario(win, Path(folder), rd, wr, pins['connect'], False)
                except Exception as exc:
                    done.set_exception(exc)
                else:
                    done.set_result(None)
            async with await asyncio.start_server(accept, '127.0.0.1', 0, ssl=clip.tls_context(cfg['listen']),
                                                   ssl_shutdown_timeout=1) as server:
                port = server.sockets[0].getsockname()[1]
                cmd = f'py -3 {root}/{Path(__file__).name} {port} {pins["listen"]} {root}'
                if SHELL:
                    cmd += ' --bench' if BENCH else ' --shell'
                args = ['ssh', *options, '-o', 'ExitOnForwardFailure=yes', '-R',
                        f'127.0.0.1:{port}:127.0.0.1:{port}', target, cmd]
                result = await asyncio.to_thread(sp.run, args, capture_output=True, timeout=40)
                print(result.stdout.decode('utf-8', 'replace'), end='')
                if result.returncode:
                    print(result.stderr.decode('utf-8', 'replace'), file=sys.stderr)
                if done.done():
                    done.result()
                if result.returncode:
                    raise RuntimeError(result.stderr.decode('utf-8', 'replace'))
                assert b'147kf-59 FILE_PRIVATE_WIN32_PASS' in result.stdout
                assert b'V3_IMAGE_PASS' in result.stdout
                await asyncio.wait_for(done, 2)
    finally:
        Trust.doClassCleanups()
        if created:
            sp.run([*ssh, f'rmdir /s /q {native} & if exist {native} (exit /b 1) else (echo FIXTURE_CLEAN)'],
                   check=True, timeout=8)


if __name__ == '__main__':
    args = [v for v in sys.argv[1:] if v not in ('--shell', '--bench')]
    if len(args) == 3:
        asyncio.run(peer(int(args[0]), args[1], Path(args[2])))
    else:
        asyncio.run(host())
