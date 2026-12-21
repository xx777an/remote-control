"""Verify a trusted candidate's remote CURS overlay in D3D backbuffer pixels.

Windows + Pillow + FFmpeg with libx264. Set TMPDIR to a scratch directory.
From the repository root:
    python -B tools/check_lan_cursor_pixels.py VIEWER_EXE FFMPEG_EXE

The candidate runs on a private noninteractive window station. Only a synthetic
Annex B file and ephemeral IPv4 loopback CURS feed are used; no user input or
screen capture. The private window is resized in place, without activating it.
With --two-output-f8, send F8 to two private fixture windows independently,
including a DEFAULT packet negative control. No physical presentation or OS
cursor verification is implied.
"""

import argparse
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import io
import json
import msvcrt
import os
from pathlib import Path
import socket
import struct
import subprocess as sp
import tempfile
import time

from PIL import Image, ImageChops

from check_rtc_foreground_desktop import (
    bind, desktop, get_info, k, name, private_control, require, station, thread, u,
)


CURS_MAGIC, SHAPE_ID = 0x43555253, 0x4517
WIDTH, HEIGHT = 37, 23
HOT_X, HOT_Y = 7, 11
SOURCE_X, SOURCE_Y = 210, 122  # POS is the bitmap origin, not (217, 133), the hotspot.
BODY, TIP = (251, 4, 173), (3, 229, 119)
# Independently fixed expected geometry for the 640x360 picture and source hotspot.
# rect is half-open. A downsizes to 320x180, B upsizes to 800x450. Both have bars.
SMALL = ((320, 300), (0, 60, 320, 240), (109, 127))
WIDE = ((960, 450), (80, 0, 880, 450), (351, 166))


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait(probe, reason, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = probe()
        if result is not None:
            return result
        time.sleep(0.02)
    raise RuntimeError(f'timed out: {reason}')


def fixture_shape(size=(WIDTH, HEIGHT), hot=(HOT_X, HOT_Y), color=BODY):
    width, height = size
    image = Image.new('RGB', size, color)
    image.putpixel(hot, TIP)
    # COLOR on the wire is top-down, 4 bytes/pixel, in BGRA order.
    bits = image.convert('RGBA').tobytes('raw', 'BGRA')
    packet = struct.pack('<IBIIHHHhhI', CURS_MAGIC, 1, SHAPE_ID, 1, width, height,
                         width * 4, *hot, len(bits)) + bits
    return image, packet


def position(visible):
    return struct.pack('<IBhhBI', CURS_MAGIC, 2, SOURCE_X, SOURCE_Y, visible, SHAPE_ID)


def verify_base(frame, video_rect):
    sample = frame.getpixel((frame.width // 2, frame.height // 2))
    check(min(sample) >= 64 and max(sample) <= 192 and max(sample) - min(sample) <= 2,
          f'expected decoded gray video, got center RGB={sample}')
    expected = Image.new('RGB', frame.size)
    expected.paste(sample, video_rect)
    check(frame.tobytes() == expected.tobytes(), f'unexpected gray video / black bars, dst={video_rect}')


def verify_overlay(base, actual, sprite, hotspot, bitmap_hot=(HOT_X, HOT_Y)):
    x, y = hotspot[0] - bitmap_hot[0], hotspot[1] - bitmap_hot[1]
    wanted_box = (x, y, x + sprite.width, y + sprite.height)
    diff = ImageChops.difference(base, actual)
    box = diff.getbbox()
    check(box == wanted_box, f'cursor bounds={box}, expected {wanted_box} (half-open)')
    expected = base.copy()
    expected.paste(sprite, (x, y))
    check(actual.tobytes() == expected.tobytes(),
          f'wrong cursor pixels: hotspot RGB={actual.getpixel(hotspot)}, expected {TIP}')
    # Count changed pixels independently of the expected rectangle calculation.
    colors = {rgb: n for n, rgb in diff.getcolors(3)}
    count = base.width * base.height - colors[(0, 0, 0)]
    expected_count = sprite.width * sprite.height
    check(count == expected_count, f'changed pixel count={count}, expected {expected_count}')
    return box, count


class Startup(c.Structure):
    _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('desk', w.LPWSTR), ('title', w.LPWSTR),
                ('position', w.DWORD * 7), ('flags', w.DWORD), ('show', w.WORD),
                ('reserved2', w.WORD), ('res2', w.LPVOID), ('std', w.HANDLE * 3)]


class Process(c.Structure):
    _fields_ = [('handle', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]


class ObjectFlags(c.Structure):
    _fields_ = [('inherit', w.BOOL), ('reserved', w.BOOL), ('flags', w.DWORD)]


@contextmanager
def launch(viewer, args, root, env, log):
    create = bind(k, 'CreateProcessW', w.BOOL, w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID,
                  w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR, c.POINTER(Startup), c.POINTER(Process))
    close = bind(k, 'CloseHandle', w.BOOL, w.HANDLE)
    wait_exit = bind(k, 'WaitForSingleObject', w.DWORD, w.HANDLE, w.DWORD)
    terminate = bind(k, 'TerminateProcess', w.BOOL, w.HANDLE, w.UINT)
    get_exit = bind(k, 'GetExitCodeProcess', w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
    flags = ObjectFlags()
    require(get_info(station(), 1, c.byref(flags), c.sizeof(flags), None))  # UOI_FLAGS
    check((flags.flags & 1) == 0, 'refusing to launch on a visible station')  # WSF_VISIBLE
    start = Startup()
    start.cb = c.sizeof(start)
    start.desk = name(station()) + chr(92) + name(desktop(thread()))
    start.flags = 0x100  # STARTF_USESTDHANDLES
    command = c.create_unicode_buffer(sp.list2cmdline([str(viewer), *args]))
    block = c.create_unicode_buffer(chr(0).join(f'{key}={val}' for key, val in sorted(env.items())) + chr(0) * 2)
    proc = Process()
    with open(os.devnull, 'rb') as stdin, log.open('wb') as output:
        input_handle = msvcrt.get_osfhandle(stdin.fileno())
        output_handle = msvcrt.get_osfhandle(output.fileno())
        start.std[:] = [input_handle, output_handle, output_handle]
        # This single-threaded launcher opens only these two inheritable handles;
        # all fixture sockets and other Python files stay non-inheritable.
        os.set_handle_inheritable(input_handle, True)
        os.set_handle_inheritable(output_handle, True)
        require(create(str(viewer), command, None, None, True, sp.CREATE_NO_WINDOW | 0x400,
                       block, str(root), c.byref(start), c.byref(proc)))  # CREATE_UNICODE_ENVIRONMENT
    def wait_done(ms):
        status = wait_exit(proc.handle, ms)
        if status == 258:  # WAIT_TIMEOUT
            return None
        check(status == 0, f'WaitForSingleObject returned {status:#x}')
        rc = w.DWORD()
        require(get_exit(proc.handle, c.byref(rc)))
        return rc.value

    try:
        require(close(proc.thread))
        yield proc.pid, wait_done
    finally:
        try:
            if wait_done(0) is None:
                # Terminate only the child represented by the creation handle, never by name.
                if not terminate(proc.handle, 1) and wait_done(0) is None:
                    raise c.WinError(c.get_last_error())
                check(wait_done(4000) is not None, 'viewer did not exit during cleanup')
        finally:
            require(close(proc.handle))


def owned_window(pid):
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    enum = bind(u, 'EnumDesktopWindows', w.BOOL, w.HANDLE, callback, w.LPARAM)
    owner = bind(u, 'GetWindowThreadProcessId', w.DWORD, w.HWND, c.POINTER(w.DWORD))
    classname = bind(u, 'GetClassNameW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
    hits = []

    @callback
    def visit(hwnd, _):
        who = w.DWORD()
        kind = c.create_unicode_buffer(64)
        if owner(hwnd, c.byref(who)) and who.value == pid:
            if classname(hwnd, kind, len(kind)) and kind.value == 'vpldec-s42':
                hits.append(hwnd)
        return True

    # EnumDesktopWindows can return FALSE for a desktop with no windows yet.
    enum(desktop(thread()), visit, 0)
    check(len(hits) <= 1, f'ambiguous viewer window for PID {pid}')
    return hits[0] if hits else None


def client_size(hwnd):
    rect = w.RECT()
    require(bind(u, 'GetClientRect', w.BOOL, w.HWND, c.POINTER(w.RECT))(hwnd, c.byref(rect)))
    return rect.right, rect.bottom


class Frames:
    def __init__(self, folder, wait_done):
        self.folder, self.wait_done, self.last = folder, wait_done, -1

    def next(self, size, reason, previous=None):
        def probe():
            rc = self.wait_done(0)
            check(rc is None, f'viewer exited ({rc}) while waiting for {reason}')
            try:
                # The viewer flushes a complete seq row only after closing the BMP.
                rows = (self.folder / 'seq.csv').read_bytes().splitlines(keepends=True)[1:]
            except FileNotFoundError:
                return None
            for row in rows:
                if not row.endswith(bytes([10])):
                    break  # writer is still appending
                seq, _, decoded, _ = row.split(b',')
                seq = int(seq)
                if seq <= self.last:
                    continue
                self.last = seq
                check(int(decoded) == 1, f'{reason}: unexpected decoded count {decoded!r}')
                raw = (self.folder / f'{seq:06d}.bmp').read_bytes()
                with Image.open(io.BytesIO(raw), formats=['BMP']) as bmp:
                    if bmp.size != size:
                        continue
                    check(len(raw) == 54 + size[0] * size[1] * 4, f'incomplete BMP {seq}')
                    image = bmp.convert('RGB')
                if previous is None or image.tobytes() != previous.tobytes():
                    return seq, image, hashlib.sha256(raw).hexdigest()
            return None
        return wait(probe, reason)


def exercise(viewer, root, env):
    sprite, shape = fixture_shape()
    log = root / 'viewer.log'
    evidence = []
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, private_control():
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        width, height = map(str, SMALL[0])
        args = ['--annexb', 'solid.h264', '--borderless', '--x', '0', '--y', '0', '--w', width, '--h', height,
                '--mouse-mode', 'absolute', '--cursor-mode', 'remote', '--cursor-shape', 'host',
                '--cursor-host', f'127.0.0.1:{port}', '--dump-every', '1', '--dump-dir', 'frames',
                '--json', 'stats.json', '--seconds', '40']
        try:
            with launch(viewer, args, root, env, log) as (pid, wait_done):
                listener.settimeout(5)
                conn, _ = listener.accept()
                with conn:
                    conn.settimeout(2)
                    hwnd = wait(lambda: owned_window(pid), 'owned viewer HWND on private desktop')
                    frames = Frames(root / 'frames', wait_done)
                    resize = bind(u, 'SetWindowPos', w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int,
                                  c.c_int, c.c_int, w.UINT)
                    post = bind(u, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
                    conn.sendall(shape + position(False))
                    for index, (size, video_rect, hotspot) in enumerate((SMALL, WIDE, SMALL)):
                        check(owned_window(pid) == hwnd, 'private viewer window changed')
                        if index:
                            # SWP_ASYNCWINDOWPOS | NOACTIVATE | NOZORDER | NOMOVE: actual WM_SIZE.
                            require(resize(hwnd, None, 0, 0, *size, 0x4016))
                        base_seq, base, _ = frames.next(size, f'{size} hidden baseline')
                        check(client_size(hwnd) == size, f'GetClientRect does not match {size} BMP')
                        verify_base(base, video_rect)
                        conn.sendall(position(True))
                        seq, image, sha = frames.next(size, f'{size} visible cursor pixels', previous=base)
                        box, changed = verify_overlay(base, image, sprite, hotspot)
                        conn.sendall(position(False))
                        hidden_seq, hidden, _ = frames.next(size, f'{size} cursor hides again', previous=image)
                        check(hidden.tobytes() == base.tobytes(), 'hidden cursor frame did not restore baseline')
                        evidence.append(dict(client=size, video_rect=video_rect, bmp_frames=(base_seq, seq, hidden_seq),
                                             bounds=box, bitmap=(box[2] - box[0], box[3] - box[1]),
                                             changed_pixels=changed, hotspot=hotspot, hotspot_rgb=image.getpixel(hotspot),
                                             hotspot_in_bitmap=(hotspot[0] - box[0], hotspot[1] - box[1]),
                                             hidden_matches_baseline=True, visible_bmp_sha256=sha))
                    check(owned_window(pid) == hwnd, 'refusing to close non-fixture window')
                    require(post(hwnd, 0x0010, 0, 0))  # WM_CLOSE, fixture HWND only
                    check(wait_done(4000) == 0, 'viewer failed to exit cleanly after WM_CLOSE')
            stats = json.loads((root / 'stats.json').read_text(encoding='utf-8'))
            check(stats['video'] == [640, 360] and stats['decoded'] == 1 and stats['decode_mode'] == 'd3d11',
                  f'unexpected source/decode result: {stats}')
            return evidence, {key: stats[key] for key in ('video', 'decode_mode', 'decoded', 'presented')}
        except Exception:
            if log.exists():
                print(log.read_text(encoding='utf-8', errors='replace'), flush=True)
            raise


def exercise_f8(viewer, root, env, output):
    # Deliberately keep the shape ID equal but vary geometry and color by output.
    bitmap_hot = (HOT_X, HOT_Y) if output == 0 else (3, 17)
    sprite, shape = fixture_shape() if output == 0 else fixture_shape((19, 31), bitmap_hot, (5, 213, 251))
    size = (320, 300)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, private_control():
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(5)
        frames_dir = f'f8-{output}'
        args = ['--annexb', 'solid.h264', '--borderless', '--x', '0', '--y', '0', '--w', '320', '--h', '300',
                '--cursor-mode', 'local', '--cursor-shape', 'host', '--display-output', str(output),
                '--cursor-host', f'127.0.0.1:{listener.getsockname()[1]}', '--dump-every', '1',
                '--dump-dir', frames_dir, '--seconds', '15']
        with launch(viewer, args, root, env, root / f'{frames_dir}.log') as (pid, wait_done):
            conn, _ = listener.accept()
            with conn, conn.makefile('rb') as feed:
                conn.settimeout(3)
                check(feed.readline(8) == f'o {output}'.encode('ascii') + bytes([10]), 'wrong CURS output preamble')
                hwnd = wait(lambda: owned_window(pid), 'owned F8 fixture window')
                post = bind(u, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
                frames = Frames(root / frames_dir, wait_done)
                _, base, _ = frames.next(size, 'baseline')
                # The solid picture gives an independent viewport measurement, not an HWND-size proxy.
                dst = base.getbbox()
                check(dst is not None and dst[2] - dst[0] == 320 and dst[3] - dst[1] == 180, f'invalid picture {dst}')
                verify_base(base, dst)
                offset = (109, 67) if output == 0 else (107, 70)
                hotspot = (dst[0] + offset[0], dst[1] + offset[1])

                def f8():
                    check(owned_window(pid) == hwnd, 'refusing to post F8 outside fixture window')
                    require(post(hwnd, 0x0100, 0x77, 0))
                    require(post(hwnd, 0x0101, 0x77, 0))

                default_id = 0x44454654
                conn.sendall(struct.pack('<IBII', CURS_MAGIC, 4, default_id, 0) +
                             struct.pack('<IBhhBI', CURS_MAGIC, 2, SOURCE_X + HOT_X, SOURCE_Y + HOT_Y, True, default_id))
                wait(lambda: b'DEFAULT - host uses the system arrow' in (root / f'{frames_dir}.log').read_bytes() or None,
                     'DEFAULT parsed')
                f8()
                _, absent, _ = frames.next(size, 'F8 with DEFAULT')
                check(absent.tobytes() == base.tobytes(), 'DEFAULT unexpectedly drew a remote bitmap')
                conn.sendall(shape + position(True))
                _, visible, _ = frames.next(size, 'F8 with full shape', previous=base)
                box, _ = verify_overlay(base, visible, sprite, hotspot, bitmap_hot)
                conn.sendall(position(False))
                _, hidden, _ = frames.next(size, 'remote cursor hidden', previous=visible)
                check(hidden.tobytes() == base.tobytes(), 'hidden POS did not remove remote bitmap')
                conn.sendall(position(True))
                _, visible_again, _ = frames.next(size, 'remote cursor visible again', previous=hidden)
                check(visible_again.tobytes() == visible.tobytes(), 'visibility change altered the cursor shape')
                f8()
                _, local, _ = frames.next(size, 'F8 back to local', previous=visible_again)
                check(local.tobytes() == base.tobytes(), 'remote overlay stuck after switching to local')
                require(post(hwnd, 0x0010, 0, 0))
                check(wait_done(4000) == 0, 'F8 fixture window did not close normally')
                return dict(output=output, default_has_no_overlay=True, full_shape_bounds=box, hotspot=hotspot,
                            bitmap_size=sprite.size, bitmap_hotspot=bitmap_hot, remote_visibility_follows=True,
                            switch_back_clears_remote_overlay=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('viewer', type=Path)
    parser.add_argument('ffmpeg', type=Path)
    parser.add_argument('--two-output-f8', action='store_true')
    args = parser.parse_args()
    viewer, ffmpeg = (path.resolve(strict=True) for path in (args.viewer, args.ffmpeg))
    sha = hashlib.sha256(viewer.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix='rtc-lan-cursor-', dir=os.environ['TMPDIR']) as tmp:
        root = Path(tmp)
        # Do not inherit opt-ins for audio, control, drag/drop or viewer debug behavior.
        system_root = os.environ['SystemRoot']
        env = dict(SystemRoot=system_root, WINDIR=system_root, PATH=str(Path(system_root) / 'System32'),
                   TEMP=tmp, TMP=tmp)
        sp.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=gray:s=640x360:r=1',
                '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-threads', '1', '-g', '1',
                '-preset', 'ultrafast', '-tune', 'zerolatency', '-f', 'h264', 'solid.h264'],
               cwd=root, env=env, check=True, timeout=10, creationflags=sp.CREATE_NO_WINDOW)
        if args.two_output_f8:
            checks = [exercise_f8(viewer, root, env, output) for output in (0, 1)]
            print(json.dumps(dict(result='F8_PASS', scope='private windows and synthetic packets',
                                  viewer_sha256=sha, outputs=checks)))
            return
        evidence, stats = exercise(viewer, root, env)
    print(json.dumps(dict(result='PASS', viewer_sha256=sha, mode='remote', source_pos=(SOURCE_X, SOURCE_Y),
                          source_hotspot=(SOURCE_X + HOT_X, SOURCE_Y + HOT_Y),
                          private_station=True, resized_same_hwnd=True, viewer_exit=0, **stats)))
    for row in evidence:
        print(json.dumps(row))


if __name__ == '__main__':
    main()
