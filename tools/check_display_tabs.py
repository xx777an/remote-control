"""Exercise the real Win32 tab messages against a private loopback capture service."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import time

from s52_negative_screen import ROOT, OPENER, wait

U = c.windll.user32
U.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
U.FindWindowExW.restype = w.HWND
U.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
U.IsWindowVisible.argtypes = [w.HWND]
U.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
U.GetWindowLongW.argtypes = [w.HWND, c.c_int]
U.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
U.ClientToScreen.argtypes = [w.HWND, c.POINTER(w.POINT)]
U.IsZoomed.argtypes = [w.HWND]
U.IsIconic.argtypes = [w.HWND]
U.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
U.SendMessageW.restype = c.c_ssize_t
DEC = ROOT / 'spikes/005-video/cpp/vpldec/bin/ffdec_client.exe'


def root_windows():
    found = []
    h = None
    while True:
        h = U.FindWindowExW(None, h, 'vpldec-s42', None)
        if not h:
            return found
        p = w.DWORD()
        U.GetWindowThreadProcessId(h, c.byref(p))
        found.append((h, p.value))


def msg(h, m, x=0, y=0):
    assert U.PostMessageW(h, m, 0, (x & 65535) | ((y & 65535) << 16))


def run(folder):
    def get(name):
        with OPENER.open(f'http://127.0.0.1:28760/{name}', timeout=.6) as response:
            return response.read()

    def status():
        return json.loads(get('warm-status'))

    def current(i):
        return json.loads(get('outputs'))['current'] == i

    host_log = folder / 'host.log'
    viewer_log = folder / 'viewer.log'
    dock_json = folder / 'dock.json'
    child_json = Path(str(dock_json) + '.display-1.json')
    viewer = None
    extra = set()
    cursor = {pid for _, pid in root_windows()}
    with host_log.open('wb') as ls, viewer_log.open('wb') as lv:
        host = sp.Popen([sys.executable, '-u', 'tools/native_stream.py', '--warm-displays',
                        '--encoder', 'spikes/005-video/cpp/vplenc/bin/vplenc-warm.exe', '--port', '28760',
                        '--udp-port', '28761', '--cursor-port', '28751', '--output-file', str(folder / 'output.txt'),
                        '--pointer-file', str(folder / 'pointer.txt'), '--log', str(folder / 'encoder'),
                        '--cursor-default', '0'], cwd=ROOT, stdout=ls, stderr=ls, creationflags=sp.CREATE_NO_WINDOW)
        try:
            assert wait(lambda: get('display-tabs') == b'0 0 1', 4)
            viewer = sp.Popen([str(DEC), '--udp', '127.0.0.1:28761', '--cursor-host', '127.0.0.1:28751',
                              '--control', '127.0.0.1:28760', '--seconds', '24', '--x', '90', '--y', '85',
                              '--w', '720', '--h', '480', '--json', str(dock_json)],
                              cwd=DEC.parent, stdout=lv, stderr=lv, creationflags=sp.CREATE_NO_WINDOW)
            h = wait(lambda: next((h for h, p in root_windows() if p == viewer.pid), None), 9)
            bar = wait(lambda: U.FindWindowExW(h, None, 'RTCDisplayTabs', None), 4)
            assert U.IsWindowVisible(bar)
            assert not (U.GetWindowLongW(h, -16) & 0x00C00000), 'system title bar still above the tabs'
            outer, row = w.RECT(), w.RECT()
            assert U.GetWindowRect(h, c.byref(outer)) and U.GetWindowRect(bar, c.byref(row))
            assert 0 <= row.top - outer.top <= 16, (row.top, outer.top)
            point = w.POINT(475, 14)
            assert U.ClientToScreen(h, c.byref(point))
            coords = (point.x & 65535) | ((point.y & 65535) << 16)
            assert U.SendMessageW(h, 0x84, 0, coords) == 2, 'empty title bar is not draggable'
            assert U.SendMessageW(bar, 0x84, 0, coords) == -1, 'child covers caption drag zone'
            px = row.right - row.left - 46 - 23
            msg(bar, 0x201, px, 14); msg(bar, 0x202, px, 14)
            assert wait(lambda: U.IsZoomed(h), 3), 'title bar maximize failed'
            assert U.GetWindowRect(bar, c.byref(row))
            px = row.right - row.left - 46 - 23
            msg(bar, 0x201, px, 14); msg(bar, 0x202, px, 14)
            assert wait(lambda: not U.IsZoomed(h), 3), 'title bar restore failed'
            assert U.GetWindowRect(bar, c.byref(row))
            px = row.right - row.left - 2 * 46 - 23
            msg(bar, 0x201, px, 14); msg(bar, 0x202, px, 14)
            assert wait(lambda: U.IsIconic(h), 3), 'title bar minimize failed'
            U.ShowWindow(w.HWND(h), 9)
            assert wait(lambda: not U.IsIconic(h), 3), 'window did not restore after minimize'
            assert U.PostMessageW(h, 0x100, 0x7a, 0)
            assert wait(lambda: not U.IsWindowVisible(bar), 3), 'F11 did not hide title bar'
            assert U.PostMessageW(h, 0x100, 0x7a, 0)
            assert wait(lambda: U.IsWindowVisible(bar), 3), 'F11 did not restore title bar'
            assert wait(lambda: len(status()) == 2 and all(x['frames'] > 0 for x in status().values()), 5)
            if len(sys.argv) > 1:
                from PIL import ImageGrab
                assert U.GetWindowRect(bar, c.byref(row))
                U.GetForegroundWindow.restype = w.HWND
                if U.GetForegroundWindow() == h:
                    ImageGrab.grab((row.left, row.top, row.right, row.bottom)).save(sys.argv[1])
                    dwm = c.windll.dwmapi.DwmGetWindowAttribute
                    dwm.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]
                    visible = w.RECT()
                    assert dwm(h, 9, c.byref(visible), c.sizeof(visible)) == 0
                    edge = ImageGrab.grab((row.left+440,visible.top,row.left+525,row.top+5)).convert('RGB')
                    edge.save(Path(sys.argv[1]).with_name('title-edge.png'))
                    white = max(sum(min(edge.getpixel((x,y))) >= 238 for x in range(edge.width)) for y in range(edge.height))
                    print(f'title edge: white={white}/{edge.width}; DWM top={visible.top}, client top={row.top}', flush=True)
                    assert white < edge.width // 2, 'white stripe above the title row'
                    grip = ((row.left + 475) & 65535) | (((row.top + 2) & 65535) << 16)
                    assert U.SendMessageW(h, 0x84, 0, grip) == 12, 'top resize grip lost'
                    assert U.SendMessageW(bar, 0x84, 0, grip) == -1
            pids = {k: v['pid'] for k, v in status().items()}
            for i in (1, 0):
                x = 104 + i * 154 + 40
                msg(bar, 0x201, x, 12); msg(bar, 0x202, x, 12)
                assert wait(lambda: current(i), 3)
                time.sleep(1)
            msg(bar, 0x201, 298, 12); time.sleep(.15)
            msg(bar, 0x200, 670, 175); time.sleep(.15)
            ghost = wait(lambda: U.FindWindowExW(None, None, 'RTCDragPreview', None), 2)
            assert U.IsWindowVisible(ghost) and U.GetWindowLongW(ghost, -20) & 0x08000000
            before, after = w.RECT(), w.RECT()
            assert U.GetWindowRect(ghost, c.byref(before))
            msg(bar, 0x200, 630, 220)
            def follows():
                return U.GetWindowRect(ghost, c.byref(after)) and (after.left-before.left, after.top-before.top) == (-40, 45)
            assert wait(follows, 2), 'drag preview did not follow the pointer'
            assert len([(h2,p) for h2,p in root_windows() if p != viewer.pid and p not in cursor]) == 0
            msg(bar, 0x202, 670, 175)
            assert wait(lambda: not U.IsWindowVisible(ghost), 2), 'drag preview leaked after release'
            pair = wait(lambda: next(((h2, p) for h2, p in root_windows() if p != viewer.pid and p not in cursor), None), 5)
            h2, p = pair
            extra.add(h2)
            assert h != h2 and U.IsWindowVisible(h) and U.IsWindowVisible(h2)
            child_bar = wait(lambda: U.FindWindowExW(h2, None, 'RTCDisplayTabs', None), 3)
            assert child_bar and U.IsWindowVisible(child_bar), 'detached window lost shared title row'
            assert not (U.GetWindowLongW(h2, -16) & 0x00C00000)
            assert U.GetWindowRect(h, c.byref(outer))
            other, child_row = w.RECT(), w.RECT()
            assert U.GetWindowRect(h2, c.byref(other)) and U.GetWindowRect(child_bar, c.byref(child_row))
            assert (other.right-other.left, other.bottom-other.top) == (outer.right-outer.left, outer.bottom-outer.top)
            assert child_row.bottom-child_row.top == row.bottom-row.top
            assert U.GetWindowTextLengthW(w.HWND(h2)) > 0
            msg(child_bar, 0x201, 144, 12); msg(child_bar, 0x202, 144, 12)
            time.sleep(3)
            if len(sys.argv) > 1 and U.GetForegroundWindow() == h2:
                dst = Path(sys.argv[1]); dst = dst.with_name(dst.stem + '-detached' + dst.suffix)
                ImageGrab.grab((child_row.left, child_row.top, child_row.right, child_row.bottom)).save(dst)
            assert current(0)
            assert pids == {k: v['pid'] for k, v in status().items()}
            x = child_row.right - child_row.left - 23
            msg(child_bar, 0x201, x, 14); msg(child_bar, 0x202, x, 14)
            assert wait(lambda: child_json.exists() and all(pid != p for _, pid in root_windows()), 6)
            time.sleep(.6)  # dock timer removes the exited child before its tab is selectable again
            msg(bar, 0x201, 298, 12); msg(bar, 0x202, 298, 12)
            assert wait(lambda: current(1), 3)
            time.sleep(2)
            assert U.GetWindowRect(bar, c.byref(row))
            px = row.right - row.left - 23
            msg(bar, 0x201, px, 14); msg(bar, 0x202, px, 14)
            assert viewer.wait(timeout=8) == 0
            a, b = (json.loads(f.read_text(encoding='utf8')) for f in (dock_json, child_json))
            for row in (a, b):
                assert row['decode_mode'] == 'd3d11' and row['presented'] > 0, row
            assert wait(lambda: status() == {}, 8)
            print('PASS title row, caption hit-test, caption controls, F11, tabs, drag-out, reattach and release',
                  pids, 'presented', a['presented'], b['presented'], flush=True)
        finally:
            for handle in extra:
                U.PostMessageW(handle, 0x10, 0, 0)
            if viewer and viewer.poll() is None:
                sp.run(['taskkill.exe', '/PID', str(viewer.pid), '/T', '/F'], capture_output=True)
            sp.run(['taskkill.exe', '/PID', str(host.pid), '/T', '/F'], capture_output=True)
            host.wait(timeout=5)
            for log in (host_log, viewer_log, *folder.glob('*.display-*.log')):
                text = log.read_text(encoding='utf8', errors='replace')
                print(text[-5200:])


if __name__ == '__main__':
    with TemporaryDirectory(dir=ROOT / 'tmp/run', ignore_cleanup_errors=True) as tmp:
        run(Path(tmp))
