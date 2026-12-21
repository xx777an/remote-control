"""Private-station viewer regression: synthetic H.264, owned HWNDs, no desktop input/capture."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ctypes as c
from ctypes import wintypes as w
import json
import os
import struct
import subprocess as sp
from tempfile import TemporaryDirectory
from threading import Thread
from traceback import print_exc

from check_lan_cursor_pixels import Frames, bind, client_size, launch, owned_window, private_control, require, u, wait as wait_value

WM_CLOSE, WM_KEYDOWN, WM_SYSCOMMAND = 0x10, 0x100, 0x112
BEGIN_SIZE, END_SIZE = 0x8390, 0x8391
CAPTION, SYSTEM_FRAME = 0xC00000, 0xCF0000
post = bind(u, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
resize = bind(u, 'SetWindowPos', w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
window_long = bind(u, 'GetWindowLongW', c.c_long, w.HWND, c.c_int)
window_text = bind(u, 'GetWindowTextW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
window_rect = bind(u, 'GetWindowRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
zoomed = bind(u, 'IsZoomed', w.BOOL, w.HWND)
find_child = bind(u, 'FindWindowExW', w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
get_window = bind(u, 'GetWindow', w.HWND, w.HWND, w.UINT)
to_screen = bind(u, 'ClientToScreen', w.BOOL, w.HWND, c.POINTER(w.POINT))
send_timeout = bind(u, 'SendMessageTimeoutW', c.c_ssize_t, w.HWND, w.UINT,
                    w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.POINTER(w.WPARAM))
menu_for = bind(u, 'GetSystemMenu', w.HMENU, w.HWND, w.BOOL)
menu_count = bind(u, 'GetMenuItemCount', c.c_int, w.HMENU)
menu_sub = bind(u, 'GetSubMenu', w.HMENU, w.HMENU, c.c_int)
menu_id = bind(u, 'GetMenuItemID', w.UINT, w.HMENU, c.c_int)
menu_text = bind(u, 'GetMenuStringW', c.c_int, w.HMENU, w.UINT, w.LPWSTR, c.c_int, w.UINT)
menu_state = bind(u, 'GetMenuState', w.UINT, w.HMENU, w.UINT, w.UINT)


def title(h):
    text = c.create_unicode_buffer(128)
    window_text(h, text, len(text))
    return text.value


def rect(h):
    r = w.RECT()
    require(window_rect(h, c.byref(r)))
    return r.left, r.top, r.right, r.bottom


def shown(h):
    # The station itself is never visible; inspect the requested child visibility.
    return bool(window_long(h, -16) & 0x10000000)


def wait(probe, reason, seconds=5):
    # These probes include predicates; False means not ready, not a result.
    return wait_value(lambda: probe() or None, reason, seconds)


def menu_items(menu):
    for i in range(menu_count(menu)):
        label = c.create_unicode_buffer(128)
        menu_text(menu, i, label, len(label), 0x400)
        yield label.value, menu_id(menu, i), menu_sub(menu, i)


def menu_command(h, group, label):
    for name, _, sub in menu_items(menu_for(h, False)):
        if name == group:
            for text, cmd, _ in menu_items(sub):
                if text == label:
                    return sub, cmd
    raise AssertionError(f'missing native system-menu action {group}/{label}')


def refuse_unowned(pid, h):
    assert owned_window(pid) == h, 'refusing to act on a non-fixture window'


def send(pid, h, msg, wp=0, lp=0):
    refuse_unowned(pid, h)
    require(post(h, msg, wp, lp))


def assert_native(h, expected):
    style = window_long(h, -16)
    assert style & SYSTEM_FRAME == SYSTEM_FRAME, f'missing native caption/controls: style={style:#x}'
    assert window_long(h, -20) & 1, 'caption must omit the default application icon (WS_EX_DLGMODALFRAME)'
    assert title(h) == expected, f'exact title expected {expected!r}; got {title(h)!r}'
    origin = w.POINT()
    require(to_screen(h, c.byref(origin)))
    left, top, right, bottom = rect(h)
    x = (left + right) // 2
    for y, expected_hit in ((top + 1, 12), (origin.y - 8, 2)):
        hit = w.WPARAM()
        packed = (x & 65535) | ((y & 65535) << 16)
        require(send_timeout(h, 0x84, 0, packed, 2, 1500, c.byref(hit)))  # WM_NCHITTEST
        assert hit.value == expected_hit, (y, hit.value, expected_hit)


def verify_picture(image):
    # Solid non-black source: its non-black bounds expose the actual GPU letterbox.
    width, height = image.size
    fit_w, fit_h = (width, width * 360 // 640) if width * 360 < height * 640 else (height * 640 // 360, height)
    fit_x, fit_y = (width - fit_w) // 2, (height - fit_h) // 2
    expected = (fit_x, fit_y, fit_x + fit_w, fit_y + fit_h)
    assert image.getbbox() == expected, (image.size, image.getbbox(), expected)
    return expected


def live_resize(viewer, root, env):
    log = root / 'resize.log'
    args = ['--annexb', 'solid.h264', '--w', '320', '--h', '240', '--x', '100', '--y', '100',
            '--dump-every', '1', '--dump-dir', 'resize', '--json', 'resize.json', '--seconds', '26']
    with private_control(), launch(viewer, args, root, env, log) as (pid, done):
        h = wait(lambda: owned_window(pid), 'resize fixture HWND')
        frames = Frames(root / 'resize', done)
        seq, image, _ = frames.next((320, 240), 'one initial decoded picture')
        assert seq == 0
        verify_picture(image)
        send(pid, h, BEGIN_SIZE)
        wait(lambda: b'entered nested size pump' in log.read_bytes(), 'enter nested sizing pump')
        x, y, right, bottom = rect(h)
        frame_w, frame_h = right - x - 320, bottom - y - 240
        evidence = []
        for width, height in ((480, 216), (384, 300), (256, 288)):
            refuse_unowned(pid, h)
            require(resize(h, None, 0, 0, width + frame_w, height + frame_h, 0x4016))
            wait(lambda: client_size(h) == (width, height), 'WM_SIZE changed the private window')
            seq, image, _ = frames.next((width, height), f'{width}x{height}: no repaint before WM_EXITSIZEMOVE')
            assert b'exited nested size pump' not in log.read_bytes()
            evidence.append(((width, height), verify_picture(image), seq))
        send(pid, h, END_SIZE)
        wait(lambda: b'exited nested size pump' in log.read_bytes(), 'exit nested sizing pump')
        send(pid, h, WM_CLOSE)
        assert done(4000) == 0
    stats = json.loads((root / 'resize.json').read_text(encoding='utf-8'))
    assert stats['decoded'] == 1 and stats['decode_mode'] == 'd3d11', stats
    print('PASS modal-resize D3D11 decoded=1 resized backbuffers (size, viewport, sequence):', evidence)


def native_shell(viewer, root, env, split_probe=None):
    active = 0
    served = set()
    coded = (root / 'solid.h264').read_bytes()

    class Control(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            nonlocal active
            if self.path == '/display-tabs':
                body = f'{active} 0 1 2'.encode('ascii')
            elif self.path.startswith('/output?n=') and self.path[-1:] in '012':
                active = int(self.path[-1])
                body = b'OK'
            elif self.path in ('/live', '/live?n=0', '/live?n=1', '/live?n=2'):
                served.add(self.path)
                body = struct.pack('<IQ', len(coded), 90000) + coded
            elif self.path.split('?')[0] in ('/pointer', '/idr'):
                body = b'OK'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    volume = root / 'volume'
    env = dict(env, RTC_AUDIO_CONTROLS=str(volume), RTC_AUDIO_WINDOWS='1')
    log = root / 'native.log'
    with ThreadingHTTPServer(('127.0.0.1', 0), Control) as server, private_control():
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            addr = f'127.0.0.1:{server.server_port}'
            args = ['--url', f'http://{addr}/live', '--control', addr, '--json', 'native.json',
                    '--x', '100', '--y', '100', '--w', '540', '--h', '340', '--seconds', '30']
            if split_probe:
                args += ['--input', split_probe.addr]
            with launch(viewer, args, root, env, log) as (pid, done):
                h = wait(lambda: owned_window(pid), 'main fixture HWND')
                wait(lambda: b'decode_mode=d3d11 ' in log.read_bytes(), 'synthetic main video decoded')
                if split_probe:
                    return split_probe.exercise(root, pid, h, done, served)
                assert_native(h, '显示屏一')
                assert b'DWM border disabled' not in log.read_bytes()
                original = rect(h)
                bar = find_child(h, None, 'RTCDisplayTabs', None)
                assert bar and shown(bar), 'docked screen selector was not shown'
                client = w.POINT()
                require(to_screen(h, c.byref(client)))
                assert rect(bar)[:2] == (client.x, client.y), 'screen selector must be below native caption'
                send(pid, h, WM_SYSCOMMAND, 0xF030)  # maximize
                wait(lambda: zoomed(h), 'native maximize')
                send(pid, h, WM_SYSCOMMAND, 0xF120)  # restore
                wait(lambda: not zoomed(h) and rect(h) == original, 'native restore')
                send(pid, h, WM_KEYDOWN, 0x7A)  # F11
                wait(lambda: not window_long(h, -16) & CAPTION and not shown(bar), 'F11 enters borderless fullscreen')
                assert title(h) == '显示屏一'
                send(pid, h, WM_KEYDOWN, 0x7A)
                wait(lambda: window_long(h, -16) & CAPTION and rect(h) == original and shown(bar),
                     'F11 restores native caption, rect and display strip')

                menu, cmd = menu_command(h, '切换显示屏', '显示屏三')
                assert menu_state(menu, cmd, 0) & 3 == 0
                send(pid, h, WM_SYSCOMMAND, cmd)
                wait(lambda: active == 2 and title(h) == '显示屏三', 'menu selection changes output and label')
                send(pid, h, WM_KEYDOWN, 0x7B)  # F12
                wait(lambda: active == 0 and title(h) == '显示屏一', 'F12 cycles through listed displays')
                send(pid, h, 0x111, 0x6B19)  # 25% on docked window
                wait(lambda: volume.is_file() and volume.read_bytes() == b'0 25', 'main audio setting')

                select, redock = menu_command(h, '切换显示屏', '显示屏二')
                _, cmd = menu_command(h, '拆分显示屏', '显示屏二')
                send(pid, h, WM_SYSCOMMAND, cmd)
                marker = wait(lambda: next(root.glob('volume.window-*.live'), None), 'detached viewer audio marker')
                child_pid = int(marker.name.split('-')[-1].split('.')[0])
                child = wait(lambda: owned_window(child_pid), 'detached fixture HWND')
                try:
                    assert_native(child, '显示屏二')
                    assert not find_child(child, None, 'RTCDisplayTabs', None), 'detached viewer has a redundant selector'
                    assert active == 0 and title(h) == '显示屏一'
                    assert all(label not in ('切换显示屏', '拆分显示屏') for label, _, _ in menu_items(menu_for(child, False)))
                    child_log = root / 'native.json.display-1.log'
                    wait(lambda: '/live?n=1' in served and b'decode_mode=d3d11 ' in child_log.read_bytes(),
                         'detached decodes its own output')
                    second = marker.with_suffix('')
                    for cmd, expected in ((0x6B4B, b'0 75'), (0x6A00, b'1 75'), (0x6A00, b'0 75')):
                        send(child_pid, child, 0x111, cmd)
                        wait(lambda: second.is_file() and second.read_bytes() == expected, 'detached audio volume/mute')
                        assert volume.read_bytes() == b'0 25'
                finally:
                    send(child_pid, child, WM_CLOSE)
                wait(lambda: not marker.exists() and not second.exists(), 'detached audio cleanup')
                wait(lambda: any(label == '显示屏二' for label, _, _ in menu_items(select)), 'dock prunes detached process')
                send(pid, h, WM_SYSCOMMAND, redock)
                wait(lambda: title(h) == '显示屏二' and active == 1, 'closed display can dock again')

                def strip_message(message, x, y):
                    refuse_unowned(pid, h)
                    assert find_child(h, None, 'RTCDisplayTabs', None) == bar
                    require(post(bar, message, 0, (x & 65535) | ((y & 65535) << 16)))

                def preview():
                    popup = find_child(None, None, 'RTCDragPreview', None)
                    return popup if popup and get_window(popup, 4) == h else None  # GW_OWNER

                # Drag the first tab out of the client strip; never move a real pointer.
                launches = log.read_bytes().count(b'display tabs: detach output=')
                strip_message(0x201, 26, 10)  # WM_LBUTTONDOWN
                strip_message(0x200, 240, 180)  # WM_MOUSEMOVE
                wait(preview, 'drag preview before dropping a display tab')
                assert log.read_bytes().count(b'display tabs: detach output=') == launches, 'created a child before tab release'
                strip_message(0x202, 240, 180)  # WM_LBUTTONUP
                wait(lambda: not preview(), 'drag preview cleaned up after release')
                closed_marker = marker
                marker = wait(lambda: next((p for p in root.glob('volume.window-*.live') if p != closed_marker), None),
                              'drag detached a window')
                drag_pid = int(marker.name.split('-')[-1].split('.')[0])
                drag_child = wait(lambda: owned_window(drag_pid), 'drag-detached HWND')
                try:
                    assert_native(drag_child, '显示屏一')
                    wait(lambda: active == 1 and title(h) == '显示屏二',
                         f'drag must preserve dock selection (observed active={active}, title={title(h)!r})')
                finally:
                    send(drag_pid, drag_child, WM_CLOSE)
                wait(lambda: not marker.exists() and owned_window(drag_pid) is None, 'drag-detached viewer exited')
                send(pid, h, WM_CLOSE)
                assert done(5000) == 0
        finally:
            server.shutdown()
            worker.join(timeout=3)
    print('PASS native caption/buttons, exact display names 1-3, maximize/restore, F11, system-menu selection/detach, tab-drag detach, F12, window-local audio')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('viewer_dir', type=Path)
    parser.add_argument('ffmpeg', type=Path)
    parser.add_argument('--case', choices=('resize', 'shell', 'split', 'all'), default='all')
    args = parser.parse_args()
    folder, ffmpeg = args.viewer_dir.resolve(strict=True), args.ffmpeg.resolve(strict=True)
    from check_split_window_input import split_windows
    failures = []
    for name, runner, exe in (('split', split_windows, 'ffdec_client.exe'), ('resize', live_resize, 'viewer_window_fixture.exe'), ('shell', native_shell, 'ffdec_client.exe')):
        if args.case not in ('all', name):
            continue
        with TemporaryDirectory(prefix=f'native-viewer-{name}-', dir=folder) as tmp:
            root = Path(tmp)
            system = os.environ['SystemRoot']
            env = dict(SystemRoot=system, WINDIR=system, PATH=str(Path(system) / 'System32'), TEMP=tmp, TMP=tmp)
            sp.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=gray:s=640x360:r=1',
                    '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-threads', '1', '-g', '1',
                    '-preset', 'ultrafast', '-tune', 'zerolatency', '-f', 'h264', 'solid.h264'],
                   cwd=root, env=env, check=True, timeout=10, creationflags=sp.CREATE_NO_WINDOW)
            try:
                runner((folder / exe).resolve(strict=True), root, env)
            except (AssertionError, RuntimeError) as exc:
                failures.append(name)
                print(f'FAIL {name}: {exc}', flush=True)
                print_exc()
                for log in root.glob('*.log'):
                    print(log.name, log.read_text(encoding='utf-8', errors='replace')[-2400:])
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
