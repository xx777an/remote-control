"""Send a native WM_DROPFILES to the release viewer (private station by default).

Run with: python -B tools/check_lan_viewer_drop_queue.py VIEWER_EXE FFMPEG_EXE
Requires the candidate's adjacent DLLs, Pillow (shared QA launcher), and libx264.
Use --compiler CLANGXX to build and run the same-station Win32/DXGI control.
Opt in separately with --xj-f-visible-console --archive PINNED.zip on the idle
local xj-f console. The owned viewer is shown without requesting activation.
Only generated files, synthetic video, and an ephemeral IPv4 loopback socket
are used. No Explorer, clipboard, desktop capture, global input, or filter changes.
The boundary under test is the viewer's local mailbox, not remote transfer.
"""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess as sp
import tempfile
import time
import zipfile

from PIL import Image

from check_lan_cursor_pixels import client_size, launch
from check_rtc_foreground_desktop import bind, desktop, inspect, k, name, private_control, require, station, thread, u
from rtc_drop import parse_mailbox

WM_DROPFILES = 0x0233
WM_CLOSE = 0x0010
WS_EX_ACCEPTFILES = 0x10
SOURCE = (640, 360)
CLIENT = (320, 300)
TITLE_DIP = 38  # Pinned candidate's custom title row, not part of the picture.
POINT = (94, 137)
OUTPUT = 2
HEADER = struct.Struct('<IiiII')  # DROPFILES: offset, POINT, fNC, fWide
shell = c.WinDLL('shell32', use_last_error=True)
alloc = bind(k, 'GlobalAlloc', w.HGLOBAL, w.UINT, c.c_size_t)
lock = bind(k, 'GlobalLock', w.LPVOID, w.HGLOBAL)
unlock = bind(k, 'GlobalUnlock', w.BOOL, w.HGLOBAL)
free = bind(k, 'GlobalFree', w.HGLOBAL, w.HGLOBAL)
global_flags = bind(k, 'GlobalFlags', w.UINT, w.HGLOBAL)
query_point = bind(shell, 'DragQueryPoint', w.BOOL, w.HGLOBAL, c.POINTER(w.POINT))
query_file = bind(shell, 'DragQueryFileW', w.UINT, w.HGLOBAL, w.UINT, w.LPWSTR, w.UINT)
post = bind(u, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
style = bind(u, 'GetWindowLongW', w.LONG, w.HWND, c.c_int)
ticks = bind(k, 'GetTickCount64', c.c_ulonglong)
STAT_KEYS = ('video', 'decoded', 'presented', 'decode_mode', 'last_present_count')
ARCHIVE_SHA256 = '7fc387eed0e4848f6efc197d3e937891c73621533835fdba3a283f5de841e04f'
VIEWER_MEMBERS = ('ffdec_client.exe', 'avcodec-63.dll', 'avdevice-63.dll', 'avfilter-12.dll',
                  'avformat-63.dll', 'avutil-61.dll', 'swresample-7.dll', 'swscale-10.dll')
foreground = bind(u, 'GetForegroundWindow', w.HWND)
window_rect = bind(u, 'GetWindowRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
pointer_pos = bind(u, 'GetCursorPos', w.BOOL, c.POINTER(w.POINT))
last_input = bind(u, 'GetLastInputInfo', w.BOOL, c.POINTER(w.DWORD))
session_for_pid = bind(k, 'ProcessIdToSessionId', w.BOOL, w.DWORD, c.POINTER(w.DWORD))


class NoDropVerdict(RuntimeError):
    pass


class ConsoleBlocked(RuntimeError):
    pass


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def log_event(**fields):
    print(json.dumps(fields), flush=True)


def stage_archive(archive, root):
    with archive.open('rb') as raw:
        sha = hashlib.file_digest(raw, 'sha256').hexdigest()
        check(sha == ARCHIVE_SHA256, f'archive SHA-256 mismatch: {sha}')
        log_event(stage='archive_pin', sha256=sha, path=str(archive))
        # Use the same open archive, and fixed names and destinations only.
        viewer_dir = root / 'viewer'
        viewer_dir.mkdir()
        ffmpeg = root / 'ffmpeg.exe'
        files = {f'viewer/{leaf}': viewer_dir / leaf for leaf in VIEWER_MEMBERS}
        files['features/ffmpeg.exe'] = ffmpeg
        with zipfile.ZipFile(raw) as bundle:
            for member, dest in files.items():
                with bundle.open('RemoteClientLanTrial/' + member) as src, dest.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
    return viewer_dir / VIEWER_MEMBERS[0], ffmpeg


def console_state():
    if socket.gethostname().casefold() != 'xj-f':
        raise ConsoleBlocked('visible mode is limited to local xj-f')
    try:
        state = inspect()
    except OSError as error:
        raise ConsoleBlocked(f'cannot verify input desktop: {error}') from error
    if not state['interactive_console']:
        raise ConsoleBlocked(f'not in active WinSta0/Default console: {state}')
    return state


def safe_origin(work, front, cursor):
    left, top, right, bottom = work
    width, height = CLIENT
    margin = 16
    for x in (left + margin, right - width - margin):
        for y in (top + margin, bottom - height - margin):
            fits = (left + margin <= x and x + width + margin <= right and
                    top + margin <= y and y + height + margin <= bottom)
            overlaps = x < front[2] and x + width > front[0] and y < front[3] and y + height > front[1]
            under_cursor = x <= cursor[0] < x + width and y <= cursor[1] < y + height
            if fits and not overlaps and not under_cursor:
                return x, y
    raise ConsoleBlocked('no unobstructed work-area corner away from foreground window and pointer')


def input_stamp():
    record = (w.DWORD * 2)(8, 0)
    require(last_input(record))
    return record[1]


def picture_rect(image, title_px):
    check(image.size == CLIENT, 'unexpected backbuffer dimensions')
    # In this fixture the whole width is used, so 640x360 becomes 320x180.
    # Center it in the area *below* the custom title bar on the visible console.
    top = (CLIENT[1] + title_px - SOURCE[1] // 2) // 2
    expected = (0, top, CLIENT[0], top + SOURCE[1] // 2)
    luma = image.convert('L')
    mask = luma.point(lambda value: 255 if value >= 64 else 0)
    rect = mask.getbbox()
    check(rect == expected, f'unexpected synthetic picture footprint: {rect}, expected {expected}')
    check(mask.crop(expected).getextrema() == (255, 255) and luma.getextrema()[1] <= 192,
          'synthetic gray picture has holes or unexpected brightness')
    return rect


class VisibleConsole:
    def __init__(self):
        self.state = console_state()
        # Match the viewer's SetProcessDPIAware before resolving any positions.
        bind(u, 'SetProcessDPIAware', w.BOOL)()
        self.input_stamp = input_stamp()
        self.foreground = foreground()
        self.guard()
        work, front, cursor = w.RECT(), w.RECT(), w.POINT()
        require(bind(u, 'SystemParametersInfoW', w.BOOL, w.UINT, w.UINT, w.LPVOID, w.UINT)(
            48, 0, c.byref(work), 0))  # SPI_GETWORKAREA, primary monitor
        require(window_rect(self.foreground, c.byref(front)))
        require(pointer_pos(c.byref(cursor)))
        self.origin = safe_origin((work.left, work.top, work.right, work.bottom),
                                  (front.left, front.top, front.right, front.bottom), (cursor.x, cursor.y))
        log_event(stage='console_preflight', session=self.state['session'], station='WinSta0',
                  desktop='Default', idle_ms=(ticks() - self.input_stamp) & 0xffffffff, origin=self.origin)

    def guard(self):
        state = console_state()
        current = input_stamp()
        if state['session'] != self.state['session']:
            raise ConsoleBlocked('console session changed')
        if current != self.input_stamp or ((ticks() - current) & 0xffffffff) < 15000:
            raise ConsoleBlocked('active or recently active local input')
        if not self.foreground or foreground() != self.foreground:
            raise ConsoleBlocked('foreground unavailable or changed; no activation requested')

    def target(self, pid, hwnd, point):
        self.guard()
        sid = w.DWORD()
        require(session_for_pid(pid, c.byref(sid)))
        check(sid.value == self.state['session'] and owned_window(pid) == hwnd,
              'refusing non-console or unowned viewer HWND')
        visible = bind(u, 'IsWindowVisible', w.BOOL, w.HWND)
        iconic = bind(u, 'IsIconic', w.BOOL, w.HWND)
        client_to_screen = bind(u, 'ClientToScreen', w.BOOL, w.HWND, c.POINTER(w.POINT))
        from_point = bind(u, 'WindowFromPoint', w.HWND, w.POINT)
        ancestor = bind(u, 'GetAncestor', w.HWND, w.HWND, w.UINT)
        dwm = c.WinDLL('dwmapi')
        get_attr = bind(dwm, 'DwmGetWindowAttribute', w.LONG, w.HWND, w.DWORD, w.LPVOID, w.DWORD)
        cloaked = w.DWORD()
        p = w.POINT(*point)
        if (not visible(hwnd) or iconic(hwnd) or client_size(hwnd) != CLIENT or
                get_attr(hwnd, 14, c.byref(cloaked), c.sizeof(cloaked)) != 0 or cloaked.value or
                not client_to_screen(hwnd, c.byref(p)) or
                (p.x, p.y) != (self.origin[0] + point[0], self.origin[1] + point[1]) or
                ancestor(from_point(p), 2) != hwnd):  # GA_ROOT
            raise ConsoleBlocked('owned viewer is hidden, moved, resized, or not hit at the proposed drop point')

    @contextmanager
    def launch(self, viewer, args, root, env, log):
        start = sp.STARTUPINFO(dwFlags=sp.STARTF_USESHOWWINDOW, wShowWindow=4)  # SW_SHOWNOACTIVATE
        with log.open('wb') as output:
            self.guard()
            with sp.Popen([str(viewer), *args], cwd=root, env=env, stdin=sp.DEVNULL,
                          stdout=output, stderr=sp.STDOUT, startupinfo=start,
                          creationflags=sp.CREATE_NO_WINDOW) as proc:
                def alive(ms):
                    try:
                        return proc.wait(timeout=ms / 1000)
                    except sp.TimeoutExpired:
                        return None
                try:
                    yield proc.pid, alive
                finally:
                    if proc.poll() is None:
                        proc.kill()  # Only this creation handle; no PID/name-wide stop.
                        proc.wait(timeout=4)


def wait(probe, stage, alive, timeout=5, timeout_error=RuntimeError):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rc = alive(0)
        check(rc is None, f'{stage}: viewer exited with {rc:#010x}' if rc is not None else stage)
        result = probe()
        if result:
            return result
        time.sleep(.012)
    raise timeout_error(f'{stage}: timed out after {timeout}s')


def owned_window(pid, kind='vpldec-s42'):
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    enum = bind(u, 'EnumDesktopWindows', w.BOOL, w.HANDLE, callback, w.LPARAM)
    owner = bind(u, 'GetWindowThreadProcessId', w.DWORD, w.HWND, c.POINTER(w.DWORD))
    classname = bind(u, 'GetClassNameW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
    hits = []

    @callback
    def visit(hwnd, _):
        who = w.DWORD()
        label = c.create_unicode_buffer(64)
        if owner(hwnd, c.byref(who)) and who.value == pid and classname(hwnd, label, len(label)):
            if label.value == kind:
                hits.append(hwnd)
        return True

    require(enum(desktop(thread()), visit, 0))
    check(len(hits) <= 1, f'ambiguous {kind} HWND for PID {pid}')
    return hits[0] if hits else None


def send_drop(pid, hwnd, point, source, kind='vpldec-s42', authorize=None):
    check(owned_window(pid, kind) == hwnd and style(hwnd, -20) & WS_EX_ACCEPTFILES,
          'refusing WM_DROPFILES: owned candidate accept-files window not found')
    wide = (str(source) + chr(0) * 2).encode('utf-16-le')
    blob = HEADER.pack(HEADER.size, *point, 0, 1) + wide
    hdrop = require(alloc(0x42, len(blob)))  # GMEM_MOVEABLE | GMEM_ZEROINIT
    try:
        c.memmove(require(lock(hdrop)), blob, len(blob))
        c.set_last_error(0)
        if not unlock(hdrop) and c.get_last_error():
            raise c.WinError(c.get_last_error())
        readback = w.POINT()
        path = c.create_unicode_buffer(len(wide) // 2)
        check(query_point(hdrop, c.byref(readback)) and (readback.x, readback.y) == point and
              query_file(hdrop, 0xffffffff, None, 0) == 1 and
              query_file(hdrop, 0, path, len(path)) and path.value == str(source),
              'sender-side Shell readback disagrees with DROPFILES fixture')
        if authorize:
            authorize(pid, hwnd, point)
        c.set_last_error(0)
        start = ticks()
        if not post(hwnd, WM_DROPFILES, hdrop, 0):
            raise RuntimeError(f'PostMessageW(WM_DROPFILES) failed: Win32 {c.get_last_error()}')
        log_event(stage='native_post', hwnd=hex(hwnd), message='WM_DROPFILES', client_point=point,
                  return_ms=ticks()-start, sender_handle_consumed=(global_flags(hdrop) == 0x8000))
    finally:
        # A successful cross-process post on this Windows build consumes the
        # original HGLOBAL. Only free it if it is still a valid local handle.
        if global_flags(hdrop) != 0x8000:  # GMEM_INVALID_HANDLE
            check(not free(hdrop), 'failed to release retained sender HGLOBAL')


def listener(stack):
    sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    sock.bind(('127.0.0.1', 0))
    sock.listen(1)
    sock.settimeout(5)
    return sock


def control(exe, root, env, source):
    kind = 'RTCPrivateDropControl'
    log = root / 'control.log'
    with launch(exe, [], root, env, log) as (pid, alive):
        try:
            wait(lambda: b'CONTROL_READY' in log.read_bytes(), 'native control ready', alive)
            hwnd = wait(lambda: owned_window(pid, kind), 'owned native control HWND', alive)
            send_drop(pid, hwnd, POINT, source, kind)
            expected = f'CONTROL_DROP client=1 x={POINT[0]} y={POINT[1]} count=1 path={source}'.encode()
            wait(lambda: expected in log.read_bytes().splitlines(), 'control receiver HDROP readback', alive)
            check(owned_window(pid, kind) == hwnd, 'refusing to close non-fixture window')
            require(post(hwnd, WM_CLOSE, 0, 0))
            check(alive(4000) == 0, 'native control did not exit zero')
        finally:
            print(log.read_text(encoding='utf-8', errors='replace'), flush=True)


def exercise(viewer, root, env, source, control_exe, console=None):
    log = root / 'viewer.log'
    mailbox = root / 'mailbox'
    ready, pending = mailbox / 'ready', mailbox / 'pending'
    mailbox.mkdir()
    env['RTC_DROP_MAILBOX'] = str(mailbox)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    with ExitStack() as stack:
        inp = listener(stack)
        ip = inp.getsockname()[1]
        if console is None:
            stack.enter_context(private_control())
        station_name, desktop_name = name(station()), name(desktop(thread()))
        if control_exe:
            log_event(stage='native_control', station=station_name, desktop=desktop_name)
            control(control_exe, root, env, source)
        x, y = console.origin if console else (0, 0)
        args = ['--annexb', 'solid.h264', '--input', f'127.0.0.1:{ip}',
                '--mouse-mode', 'absolute', '--cursor-shape', 'video', '--display-output', str(OUTPUT),
                '--borderless', '--x', str(x), '--y', str(y), '--w', '320', '--h', '300',
                '--dump-every', '1', '--dump-dir', 'frames', '--json', 'stats.json', '--seconds', '20']
        hwnd = None
        stats_path = root / 'stats.json'
        try:
            launcher = console.launch if console else launch
            pid, alive = stack.enter_context(launcher(viewer, args, root, env, log))
            log_event(stage='launch', pid=pid, station=station_name, desktop=desktop_name,
                      station_visible=console is not None, input_port=ip)
            sink, _ = inp.accept()
            stack.enter_context(sink)
            seq = root / 'frames' / 'seq.csv'

            def decoded():
                if seq.exists():
                    for row in seq.read_bytes().splitlines()[1:]:
                        cols = row.split(b',')
                        if len(cols) == 4 and cols[2] == b'1':
                            return int(cols[0]) + 1
                return None

            attempts = wait(decoded, 'decoded backbuffer for synthetic frame', alive)
            observed = ticks()
            log_event(stage='backbuffer', synthetic_frame=1, present_attempt=attempts)
            hwnd = wait(lambda: owned_window(pid), 'owned candidate HWND on selected desktop', alive)
            check(style(hwnd, -20) & WS_EX_ACCEPTFILES, 'owned HWND missing WS_EX_ACCEPTFILES')
            check(client_size(hwnd) == CLIENT, f'expected {CLIENT}, actual {client_size(hwnd)}')
            fields = {}
            picture_top, bar_y = 60, 30  # Legacy private control geometry.
            if console:
                dpi = require(bind(u, 'GetDpiForWindow', w.UINT, w.HWND)(hwnd))
                title_px = (TITLE_DIP * dpi + 48) // 96
                with Image.open(seq.parent / f'{attempts - 1:06d}.bmp') as image:
                    rect = picture_rect(image, title_px)
                picture_top = rect[1]
                check(title_px < picture_top <= POINT[1] < rect[3], 'fixture drop points no longer fit the picture and bar')
                bar_y = (title_px + picture_top) // 2
                console.target(pid, hwnd, POINT)
                fields = dict(visible=True, hit_verified=True, foreground_unchanged=True,
                              session=console.state['session'], synthetic_picture_rect=rect, title_px=title_px)
            log_event(stage='owned_window', pid=pid, hwnd=hex(hwnd), client_size=CLIENT,
                      accepts_files=True, **fields)

            def expect(label, point, expected, budget=1.3):
                lines_before = len(log.read_bytes().splitlines())
                issued = ticks()
                log_event(stage='drop_case', case=label, ms_since_backbuffer_readback=issued-observed)
                send_drop(pid, hwnd, point, source, authorize=console.target if console else None)

                def response():
                    for line in log.read_bytes().splitlines()[lines_before:]:
                        if line in (b'file drop: queued', b'file drop: not accepted'):
                            return line.decode('ascii')
                    return None

                actual = wait(response, f'{label}: no candidate drop-handler verdict after native post',
                              alive, timeout=budget, timeout_error=NoDropVerdict)
                check(actual == expected, f'{label}: expected {expected!r}, observed {actual!r}')
                log_event(stage='viewer_verdict', case=label, verdict=actual, pending=pending.is_file())
                return issued

            ready.touch(exist_ok=False)
            issued = expect('in_picture', POINT, 'file drop: queued')
            record = pending.read_bytes()
            point, paths = parse_mailbox(record, ticks())
            stamp, = struct.unpack_from('<Q', record)
            check(issued <= stamp <= ticks(), 'mailbox timestamp predates drop')
            mapped = (OUTPUT, *SOURCE, POINT[0] * 2, (POINT[1] - picture_top) * 2)
            check(point == mapped and paths == (str(source),), f'unexpected mailbox point/paths: {point!r}, {paths!r}')
            check(hashlib.sha256(source.read_bytes()).hexdigest() == before, 'source file changed')
            log_event(stage='mailbox_verified', point=point, basename=source.name, count=len(paths),
                      bytes=len(record), tick_ms=stamp-issued, sha256=before)
            expect('occupied_queue', (POINT[0] + 1, POINT[1]), 'file drop: not accepted')
            check(pending.read_bytes() == record and sorted(p.name for p in mailbox.iterdir()) == ['pending', 'ready'],
                  'occupied mailbox got overwritten or leaked a stage file')
            pending.unlink()
            expect('letterbox_bar', (POINT[0], bar_y), 'file drop: not accepted')
            check(not pending.exists(), 'letterbox drop produced pending file')
            ready.unlink()
            expect('mailbox_not_ready', POINT, 'file drop: not accepted')
            check(not list(mailbox.iterdir()), 'drop without ready marker left mailbox files')
            check(hashlib.sha256(source.read_bytes()).hexdigest() == before, 'source file changed')
            if console:
                console.guard()

            check(owned_window(pid) == hwnd, 'refusing to close non-fixture window')
            require(post(hwnd, WM_CLOSE, 0, 0))
            check(alive(6000) == 0, 'candidate did not exit zero after WM_CLOSE')
            stats = json.loads(stats_path.read_text(encoding='utf-8'))
            check(stats['video'] == list(SOURCE) and stats['decode_mode'] == 'd3d11' and
                  stats['decoded'] == 1, f'unexpected viewer video stats: {stats}')
            if console:
                check(stats['presented'] > 0 and stats['last_present_count'] > 0,
                      'no viewer present counted')
                check(b'input events sent: 0' in log.read_bytes().splitlines(), 'viewer forwarded input')
                console.guard()
            return {key: stats[key] for key in STAT_KEYS}
        except Exception:
            if hwnd and alive(0) is None and owned_window(pid) == hwnd:
                require(post(hwnd, WM_CLOSE, 0, 0))
                rc = alive(5000)
                stats = json.loads(stats_path.read_text(encoding='utf-8')) if rc == 0 and stats_path.exists() else {}
                log_event(stage='failure_shutdown', viewer_exit=rc, mailbox=sorted(p.name for p in mailbox.iterdir()),
                          source_preserved=hashlib.sha256(source.read_bytes()).hexdigest() == before,
                          **{key: stats.get(key) for key in STAT_KEYS})
            raise
        finally:
            if log.exists():
                print('--- candidate viewer log ---', flush=True)
                print(log.read_text(encoding='utf-8', errors='replace'), flush=True)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument('viewer', nargs='?', type=Path)
    p.add_argument('ffmpeg', nargs='?', type=Path)
    p.add_argument('--archive', type=Path, help='stage just the viewer, DLLs, and FFmpeg from the pinned ZIP')
    p.add_argument('--xj-f-visible-console', action='store_true', help='opt in on the idle local xj-f console')
    p.add_argument('--compiler', type=Path, help='optional mingw-w64 clang++ for same-station native controls')
    a = p.parse_args(argv)
    if a.xj_f_visible_console and (not a.archive or a.compiler):
        p.error('--xj-f-visible-console requires --archive and cannot be used with --compiler')
    if (a.archive and (a.viewer or a.ffmpeg)) or (not a.archive and not (a.viewer and a.ffmpeg)):
        p.error('give either --archive ZIP or VIEWER_EXE FFMPEG_EXE')
    return a


def main():
    a = arguments()
    scope = dict(boundary='WM_DROPFILES to candidate local mailbox', private_station=not a.xj_f_visible_console)
    try:
        console = VisibleConsole() if a.xj_f_visible_console else None
    except ConsoleBlocked as error:
        log_event(result='BLOCKED', reason=str(error), scratch_created=False, **scope)
        return 1
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes' / 'cache' / 'scratch'
    blocked = None
    with tempfile.TemporaryDirectory(prefix='rtc-native-drop-', dir=scratch) as tmp:
        root = Path(tmp)
        if a.archive:
            viewer, ffmpeg = stage_archive(a.archive.resolve(strict=True), root)
        else:
            viewer, ffmpeg = a.viewer.resolve(strict=True), a.ffmpeg.resolve(strict=True)
        sha = hashlib.sha256(viewer.read_bytes()).hexdigest()
        log_event(stage='candidate', path=str(viewer), sha256=sha, scratch=str(root))
        system_root = os.environ['SystemRoot']
        env = dict(SystemRoot=system_root, WINDIR=system_root, PATH=str(Path(system_root) / 'System32'),
                   TEMP=tmp, TMP=tmp)
        control_exe = None
        if a.compiler:
            control_exe = root / 'control.exe'
            result = sp.run([str(a.compiler.resolve(strict=True)), '-target', 'x86_64-w64-mingw32', '-std=c++17',
                             '-fuse-ld=lld', '-static',
                             str(Path(__file__).resolve().with_name('check_lan_viewer_drop_control.cpp')),
                             '-o', str(control_exe), '-ld3d11', '-ldxgi', '-luuid', '-lshell32', '-luser32'],
                            cwd=root, timeout=30, stderr=sp.STDOUT, stdout=sp.PIPE, creationflags=sp.CREATE_NO_WINDOW)
            check(result.returncode == 0, result.stdout.decode(errors='replace'))
        sp.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=gray:s=640x360:r=1',
                '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-threads', '1', '-g', '1',
                '-preset', 'ultrafast', '-tune', 'zerolatency', '-bsf:v', 'filter_units=remove_types=6',
                '-f', 'h264', 'solid.h264'], cwd=root,
               env=env, check=True, timeout=10, creationflags=sp.CREATE_NO_WINDOW)
        source = root / ('owned-' + root.name + '-\u6587\u4ef6-\U0001f4c4.txt')
        source.write_bytes(b'only this probe owns this file: ' + root.name.encode('ascii'))
        try:
            stats = exercise(viewer, root, env, source, control_exe, console)
        except (NoDropVerdict, ConsoleBlocked) as error:
            blocked = str(error)
    check(not root.exists(), 'scratch tree remains')
    scope.update(viewer_sha256=sha, scratch_removed=True)
    if blocked:
        log_event(result='BLOCKED', reason=blocked, **scope)
        return 1
    log_event(result='PASS', source_preserved=True, viewer_exit=0, **scope, **stats)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
