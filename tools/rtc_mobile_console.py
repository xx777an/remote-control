"""Console-user helper for the Android gateway (clipboard, later audio).

The gateway runs as a service. Clipboard/audio belong to the active console
session, so each channel launches this tiny helper under the console user's
token, on WinSta0\\Default, and talks to it over a loopback socket guarded by
an ephemeral key in the child's environment.
"""
import argparse
import asyncio
import ctypes
from ctypes import wintypes
import hmac
import os
import secrets
import struct
import subprocess
import sys
import time

FRAME = struct.Struct('!BI')
HEARTBEAT, TEXT, REQUEST, EMPTY = 0, 1, 2, 3
OPUSHEAD, OPUS = 4, 5
IMAGE, FILEBEGIN, FILEDATA, FILEEND, FILESDONE = 6, 7, 8, 9, 10
MAX_TEXT = 1024 * 1024
MAX_OPUS = 8192
MAX_IMAGE = 32 * 1024 * 1024 + 124
MAX_META = 4096
MAX_CHUNK = 256 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_FILES = 16
_LIMITS = {TEXT: MAX_TEXT, OPUSHEAD: 64, OPUS: MAX_OPUS, IMAGE: MAX_IMAGE,
           FILEBEGIN: MAX_META, FILEDATA: MAX_CHUNK, FILEEND: 0, FILESDONE: 0}
_BODY_KINDS = (TEXT, OPUSHEAD, OPUS, IMAGE, FILEBEGIN, FILEDATA)


def pack(kind, body=b''):
    if kind not in (HEARTBEAT, TEXT, REQUEST, EMPTY, OPUSHEAD, OPUS, IMAGE,
                    FILEBEGIN, FILEDATA, FILEEND, FILESDONE):
        raise ValueError('kind')
    limit = _LIMITS.get(kind, 0)
    if len(body) > limit:
        raise ValueError('large')
    if kind not in _BODY_KINDS and body:
        raise ValueError('body')
    return FRAME.pack(kind, len(body)) + body


def valid_text(text):
    if not isinstance(text, str) or not text or '\x00' in text or len(text) > MAX_TEXT:
        return False
    try:
        raw = text.encode('utf-8', 'strict')
    except UnicodeError:
        return False
    return 0 < len(raw) <= MAX_TEXT


async def clip_main(port, key):
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(here, 'features'), here):
        if os.path.isfile(os.path.join(candidate, 'clipboard_text.py')):
            if candidate not in sys.path:
                sys.path.insert(0, candidate)
            break
    from clipboard_text import WinClipboard
    clipboard = WinClipboard(images=True, files=True)
    reader = writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', port), 6)
        writer.write(('HELLO ' + key + '\n').encode('ascii'))
        await asyncio.wait_for(writer.drain(), 3)

        send_lock = asyncio.Lock()

        async def send_files(paths):
            import json
            sent = 0
            total = 0
            for path in paths:
                try:
                    if not os.path.isfile(path):
                        continue
                    size = os.path.getsize(path)
                except OSError:
                    continue
                if size < 0 or size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES or sent >= MAX_FILES:
                    continue
                name = os.path.basename(path)
                name = ''.join(ch for ch in name if ord(ch) >= 32 and ch not in '/\\:*?"<>|')
                if not name or name in ('.', '..'):
                    continue
                meta = json.dumps({'name': name, 'size': int(size)}, ensure_ascii=False).encode('utf-8')
                if len(meta) > MAX_META:
                    continue
                writer.write(pack(FILEBEGIN, meta))
                await asyncio.wait_for(writer.drain(), 5)
                try:
                    with open(path, 'rb') as src:
                        while True:
                            chunk = src.read(MAX_CHUNK)
                            if not chunk:
                                break
                            writer.write(pack(FILEDATA, chunk))
                            await asyncio.wait_for(writer.drain(), 5)
                finally:
                    writer.write(pack(FILEEND))
                    await asyncio.wait_for(writer.drain(), 5)
                sent += 1
                total += size
            writer.write(pack(FILESDONE))
            await asyncio.wait_for(writer.drain(), 5)
            return sent

        async def send_one(item):
            if isinstance(item, str):
                if valid_text(item):
                    return pack(TEXT, item.encode('utf-8'))
                return None
            if isinstance(item, (bytes, bytearray)):
                data = bytes(item)
                if len(data) > MAX_IMAGE:
                    return None
                return pack(IMAGE, data)
            if isinstance(item, tuple):
                if not item:
                    return None
                async with send_lock:
                    await send_files(item)
                return None
            return None

        async def send():
            last = 0.0
            while True:
                item = clipboard.poll()
                packet = None
                if item is not None:
                    packet = await send_one(item)
                now = time.monotonic()
                if packet is not None or now - last >= 2.0:
                    async with send_lock:
                        writer.write(packet if packet is not None else pack(HEARTBEAT))
                        await asyncio.wait_for(writer.drain(), 5)
                    last = now
                await asyncio.sleep(0.05)

        import shutil
        import subprocess
        import tempfile
        ffmpeg = None
        for cand in (os.environ.get('RTC_FFMPEG', ''),
                     os.path.join(here, 'features', 'ffmpeg.exe'),
                     os.path.join(here, '..', 'features', 'ffmpeg.exe'),
                     os.path.join(here, '..', '..', 'features', 'ffmpeg.exe'),
                     shutil.which('ffmpeg') or ''):
            if cand and os.path.isfile(cand):
                ffmpeg = cand
                break
        if ffmpeg is None and os.path.isfile(r'C:\rtc-numeric\RemoteClientLanTrial\features\ffmpeg.exe'):
            ffmpeg = r'C:\rtc-numeric\RemoteClientLanTrial\features\ffmpeg.exe'

        def compressed_to_dib(data):
            if ffmpeg is None:
                raise ValueError('ffmpeg missing')
            work = tempfile.mkdtemp(prefix='rtc-clip-in-')
            try:
                src = os.path.join(work, 'in.img')
                dst = os.path.join(work, 'out.bmp')
                with open(src, 'wb') as fh:
                    fh.write(data)
                r = subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-i', src,
                                    '-frames:v', '1', '-f', 'image2', '-vcodec', 'bmp', dst],
                                   capture_output=True, timeout=25)
                if r.returncode != 0 or not os.path.isfile(dst):
                    raise ValueError('image decode failed')
                with open(dst, 'rb') as fh:
                    raw = fh.read()
                if raw[:2] != b'BM' or len(raw) <= 14:
                    raise ValueError('bmp')
                return raw[14:]
            finally:
                shutil.rmtree(work, ignore_errors=True)

        def apply_retry(fn, value):
            for _ in range(12):
                if fn(value):
                    return
                time.sleep(0.04)

        async def receive():
            incoming_out = None
            incoming_path = None
            incoming_expected = 0
            incoming_written = 0
            incoming_paths = []
            while True:
                head = await reader.readexactly(FRAME.size)
                kind, size = FRAME.unpack(head)
                caps = {TEXT: MAX_TEXT, IMAGE: MAX_IMAGE, FILEBEGIN: MAX_META,
                        FILEDATA: MAX_CHUNK, HEARTBEAT: 0, REQUEST: 0, EMPTY: 0,
                        FILEEND: 0, FILESDONE: MAX_META}
                if kind not in caps or size > caps[kind]:
                    raise ValueError('large/kind')
                body = await reader.readexactly(size) if size else b''
                if kind == HEARTBEAT or kind == EMPTY:
                    continue
                if kind == REQUEST:
                    text = clipboard.poll(True)
                    packet = pack(TEXT, text.encode('utf-8')) if text is not None and valid_text(text) else pack(EMPTY)
                    async with send_lock:
                        writer.write(packet)
                        await asyncio.wait_for(writer.drain(), 5)
                    continue
                if kind == TEXT:
                    text = body.decode('utf-8', 'strict')
                    if not valid_text(text):
                        raise ValueError('text')
                    apply_retry(clipboard.apply, text)
                    continue
                if kind == IMAGE:
                    dib = await asyncio.to_thread(compressed_to_dib, body)
                    apply_retry(clipboard.apply, dib)
                    continue
                if kind == FILEBEGIN:
                    if incoming_out is not None:
                        incoming_out.close()
                        incoming_out = None
                    import json
                    meta = json.loads(body.decode('utf-8'))
                    name = str(meta.get('name', 'file'))
                    name = ''.join(ch for ch in name if ord(ch) >= 32 and ch not in '/\\:*?"<>|').strip()
                    if not name or name in ('.', '..'):
                        name = 'file'
                    fsize = int(meta.get('size', -1))
                    if fsize < 0 or fsize > MAX_FILE_BYTES:
                        raise ValueError('file size')
                    incoming_dir = tempfile.mkdtemp(prefix='rtc-clip-file-')
                    incoming_path = os.path.join(incoming_dir, name)
                    incoming_out = open(incoming_path, 'wb')
                    incoming_expected = fsize
                    incoming_written = 0
                    continue
                if kind == FILEDATA:
                    if incoming_out is None:
                        raise ValueError('no file')
                    if incoming_written + len(body) > incoming_expected:
                        raise ValueError('file overflow')
                    incoming_out.write(body)
                    incoming_written += len(body)
                    continue
                if kind == FILEEND:
                    if incoming_out is not None:
                        incoming_out.close()
                        incoming_out = None
                    if incoming_path:
                        incoming_paths.append(incoming_path)
                        incoming_path = None
                    continue
                if kind == FILESDONE:
                    if incoming_out is not None:
                        incoming_out.close()
                        incoming_out = None
                    if incoming_path:
                        incoming_paths.append(incoming_path)
                        incoming_path = None
                    if incoming_paths:
                        apply_retry(clipboard.apply_files, list(incoming_paths))
                        for p in incoming_paths:
                            try:
                                os.remove(p)
                                os.rmdir(os.path.dirname(p))
                            except OSError:
                                pass
                    incoming_paths = []
                    continue

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
        clipboard.destroy(clipboard.hwnd)


async def audio_main(port, key):
    here = os.path.dirname(os.path.abspath(__file__))
    features = os.path.join(here, 'features')
    capture_exe = os.path.join(features, 'rtc_audio_capture.exe')
    ffmpeg_exe = os.path.join(features, 'ffmpeg.exe')
    if not (os.path.isfile(capture_exe) and os.path.isfile(ffmpeg_exe)):
        raise RuntimeError('audio assets')
    reader = writer = None
    capture = encoder = None
    pcm_task = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', port), 6)
        writer.write(('HELLO ' + key + '\n').encode('ascii'))
        await asyncio.wait_for(writer.drain(), 3)
        capture = await asyncio.create_subprocess_exec(capture_exe, '--endpoint',
                                                       stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.DEVNULL)
        encoder = await asyncio.create_subprocess_exec(
            ffmpeg_exe, '-nostdin', '-v', 'error', '-probesize', '32', '-analyzeduration', '1',
            '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0',
            '-c:a', 'libopus', '-application', 'lowdelay', '-frame_duration', '10',
            '-b:a', '96k', '-page_duration', '10000', '-flush_packets', '1', '-f', 'opus', 'pipe:1',
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)

        async def pcm():
            while True:
                block = await capture.stdout.read(4096)
                if not block:
                    return
                encoder.stdin.write(block)
                await asyncio.wait_for(encoder.stdin.drain(), 2)

        pcm_task = asyncio.create_task(pcm())

        async def exact(stream, n):
            buf = bytearray()
            while len(buf) < n:
                part = await stream.read(n - len(buf))
                if not part:
                    return None
                buf += part
            return bytes(buf)

        async def stream_pages():
            pending = bytearray()
            head = False
            tags = False
            writer.transport.set_write_buffer_limits(high=16384, low=8192)
            while True:
                page = await exact(encoder.stdout, 27)
                if page is None:
                    raise EOFError('encoder ended')
                if page[:4] != b'OggS':
                    raise ValueError('ogg')
                count = page[26]
                laces = await exact(encoder.stdout, count)
                if laces is None:
                    raise EOFError('encoder ended')
                total = sum(laces)
                payload = await exact(encoder.stdout, total)
                if payload is None:
                    raise EOFError('encoder ended')
                offset = 0
                for lace in laces:
                    pending += payload[offset:offset + lace]
                    offset += lace
                    if lace < 255:
                        packet = bytes(pending)
                        pending.clear()
                        if not head:
                            if packet.startswith(b'OpusHead') and len(packet) <= 64:
                                writer.write(pack(OPUSHEAD, packet))
                                await asyncio.wait_for(writer.drain(), 5)
                                head = True
                            continue
                        if not tags and packet.startswith(b'OpusTags'):
                            tags = True
                            continue
                        if packet and len(packet) <= MAX_OPUS:
                            writer.write(pack(OPUS, packet))
                            await asyncio.wait_for(writer.drain(), 5)

        async def peer_closed():
            try:
                await reader.read(1)
            except Exception:
                pass

        pages = asyncio.create_task(stream_pages())
        closed = asyncio.create_task(peer_closed())
        done, pending = await asyncio.wait((pages, closed, pcm_task), return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            with suppress_exc():
                task.result()
    finally:
        if pcm_task is not None and not pcm_task.done():
            pcm_task.cancel()
            try:
                await pcm_task
            except BaseException:
                pass
        for proc in (capture, encoder):
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            if proc is not None:
                try:
                    await proc.wait()
                except Exception:
                    pass
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class suppress_exc:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return exc_type is not None


class ConsoleChild:
    def __init__(self, pid, handle):
        self.pid = pid
        self._handle = handle

    def stop(self, grace=2000):
        handle, self._handle = self._handle, None
        if not handle:
            return
        try:
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            if kernel32.WaitForSingleObject(handle, grace) != 0:
                kernel32.TerminateProcess(handle, 1)
                kernel32.WaitForSingleObject(handle, 1000)
            kernel32.CloseHandle(handle)
        except Exception:
            pass


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR),
        ('lpDesktop', wintypes.LPWSTR), ('lpTitle', wintypes.LPWSTR),
        ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
        ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD),
        ('dwXCountChars', wintypes.DWORD), ('dwYCountChars', wintypes.DWORD),
        ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
        ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD),
        ('lpReserved2', ctypes.c_void_p), ('hStdInput', wintypes.HANDLE),
        ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
        ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD),
    ]


def spawn_console(script, args, env_extra=None, cwd=None):
    """Start a helper as the active console user. Raises PermissionError if unavailable."""
    if os.name != 'nt':
        raise PermissionError('console')
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    userenv = ctypes.WinDLL('userenv', use_last_error=True)
    wts = ctypes.WinDLL('wtsapi32', use_last_error=True)
    k32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
    session = k32.WTSGetActiveConsoleSessionId()
    if session == 0xFFFFFFFF:
        raise PermissionError('console')
    wts.WTSQueryUserToken.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    wts.WTSQueryUserToken.restype = wintypes.BOOL
    base = wintypes.HANDLE()
    if not wts.WTSQueryUserToken(session, ctypes.byref(base)):
        raise PermissionError('console')
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    primary = wintypes.HANDLE()
    adv.DuplicateTokenEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                     ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)]
    adv.DuplicateTokenEx.restype = wintypes.BOOL
    try:
        if not adv.DuplicateTokenEx(base, 0xF01FF, None, 2, 1, ctypes.byref(primary)):
            raise PermissionError('console')
    finally:
        k32.CloseHandle(base)
    # The child runs with the console user's profile paths; keep system PATH intact.
    profile = None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = wintypes.DWORD(len(buf))
        userenv.GetUserProfileDirectoryW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        userenv.GetUserProfileDirectoryW.restype = wintypes.BOOL
        if userenv.GetUserProfileDirectoryW(primary, buf, ctypes.byref(n)):
            profile = buf.value
    except Exception:
        profile = None
    env = dict(os.environ)
    if profile:
        env['USERPROFILE'] = profile
        env['HOME'] = profile
        env['APPDATA'] = os.path.join(profile, 'AppData', 'Roaming')
        env['LOCALAPPDATA'] = os.path.join(profile, 'AppData', 'Local')
        env['TEMP'] = os.path.join(profile, 'AppData', 'Local', 'Temp')
        env['TMP'] = env['TEMP']
        env['USERNAME'] = os.path.basename(profile)
        env['HOMEDRIVE'], env['HOMEPATH'] = os.path.splitdrive(profile)
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    block = '\0'.join('%s=%s' % (k, v) for k, v in sorted(env.items(), key=lambda kv: kv[0].casefold())) + '\0\0'
    env_buf = ctypes.create_unicode_buffer(block)
    cmdline = subprocess.list2cmdline([sys.executable, '-B', os.path.abspath(script), *args])
    cmd_buf = ctypes.create_unicode_buffer(cmdline)
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = 'winsta0\\default'
    si.dwFlags = 0x1
    si.wShowWindow = 0
    pi = PROCESS_INFORMATION()
    flags = 0x00000400 | 0x08000000  # UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
    workdir = cwd or os.path.dirname(os.path.abspath(script))
    adv.CreateProcessAsUserW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                         wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                         ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    adv.CreateProcessAsUserW.restype = wintypes.BOOL
    adv.CreateProcessWithTokenW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR,
                                            wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                            wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
                                            ctypes.POINTER(PROCESS_INFORMATION)]
    adv.CreateProcessWithTokenW.restype = wintypes.BOOL
    env_ptr = ctypes.cast(env_buf, ctypes.c_void_p)
    ok = adv.CreateProcessAsUserW(primary, None, cmd_buf, None, None, False, flags,
                                  env_ptr, workdir, ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        err = ctypes.get_last_error()
        ok = adv.CreateProcessWithTokenW(primary, 1, None, cmd_buf, flags,
                                         env_ptr, workdir, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            last = ctypes.get_last_error()
            k32.CloseHandle(primary)
            raise OSError(last or err, 'console process')
    k32.CloseHandle(primary)
    k32.CloseHandle(pi.hThread)
    return ConsoleChild(int(pi.dwProcessId), pi.hProcess)



async def privacy_main(port, key):
    """Show a topmost black screen on the console desktop that screen capture skips."""
    import asyncio as aio
    import ctypes
    from ctypes import wintypes
    reader, writer = await aio.open_connection('127.0.0.1', port)
    try:
        writer.write(('HELLO ' + key + '\n').encode('ascii'))
        await writer.drain()
        u = ctypes.WinDLL('user32', use_last_error=True)
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE]
        u.CreateWindowExW.restype = wintypes.HWND
        u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.SetWindowDisplayAffinity.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        x = u.GetSystemMetrics(76); y = u.GetSystemMetrics(77)
        w = u.GetSystemMetrics(78); h = u.GetSystemMetrics(79)
        ex = 0x00000008 | 0x00000080 | 0x08000000 | 0x00000020  # topmost|toolwindow|noactivate|transparent
        style = 0x80000000 | 0x10000000 | 0x00000004  # popup|visible|SS_BLACKRECT
        hwnd = u.CreateWindowExW(ex, 'STATIC', None, style, x, y, w, h, None, None, None, None)
        if not hwnd:
            raise OSError(ctypes.get_last_error(), 'privacy overlay')
        affinity = bool(u.SetWindowDisplayAffinity(hwnd, 0x00000011))
        u.ShowWindow(hwnd, 5)
        u.UpdateWindow.argtypes = [wintypes.HWND]
        u.UpdateWindow(hwnd)
        stop = aio.Event()

        async def watch():
            while True:
                data = await reader.read(64)
                if not data:
                    stop.set(); return
        watcher = aio.create_task(watch())
        msg = wintypes.MSG()
        try:
            while not stop.is_set():
                while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    u.TranslateMessage(ctypes.byref(msg)); u.DispatchMessageW(ctypes.byref(msg))
                await aio.sleep(0.05)
        finally:
            watcher.cancel()
            u.DestroyWindow(hwnd)
            writer.close()
            try: await writer.wait_closed()
            except OSError: pass
    except Exception:
        writer.close()
        raise


async def lock_main(port, key):
    reader, writer = await asyncio.open_connection('127.0.0.1', port)
    try:
        writer.write(('HELLO ' + key + '\n').encode('ascii'))
        await writer.drain()
        import ctypes
        await asyncio.sleep(0.05)
        ctypes.WinDLL('user32').LockWorkStation()
    finally:
        writer.close()
        try: await writer.wait_closed()
        except OSError: pass

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=('clip', 'audio', 'privacy', 'lock'), default='clip')
    ap.add_argument('--port', type=int, required=True)
    args = ap.parse_args()
    key = os.environ.get('RTC_MOBILE_KEY', '')
    if not key:
        raise SystemExit(2)
    if args.mode == 'clip':
        asyncio.run(clip_main(args.port, key))
    elif args.mode == 'audio':
        asyncio.run(audio_main(args.port, key))
    elif args.mode == 'privacy':
        asyncio.run(privacy_main(args.port, key))
    elif args.mode == 'lock':
        asyncio.run(lock_main(args.port, key))


if __name__ == '__main__':
    main()
