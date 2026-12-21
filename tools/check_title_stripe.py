"""Check the native viewer title edge using synthetic video, no capture service/input.

Run in an interactive Windows session: python tools/check_title_stripe.py VIEWER FFMPEG
Run on an idle test desktop: the disposable viewer is briefly topmost and does
not inject mouse or keyboard input. The test does not force foreground focus.
"""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import time

from PIL import ImageGrab
from check_display_tabs import U, root_windows

D = c.windll.dwmapi
D.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, c.c_void_p, w.DWORD]
U.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
U.SetProcessDpiAwarenessContext.argtypes = [w.HANDLE]
D.DwmFlush.restype = c.c_long

WM_SYSCOMMAND = 0x112
SC_MAXIMIZE, SC_RESTORE = 0xF030, 0xF120


def until(fn, message):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(.025)
    raise AssertionError(message)


def check_edge(h, bar, label, background=None, *, resize_grip=True):
    visible, row = w.RECT(), w.RECT()
    assert D.DwmGetWindowAttribute(h, 9, c.byref(visible), c.sizeof(visible)) == 0
    assert U.GetWindowRect(bar, c.byref(row))
    assert visible.top == row.top, (label, 'gap above title', visible.top, row.top)
    # Sample empty caption space. For the first frame, require visible video;
    # later require the same title background (the file may have hit EOF).
    x = row.left + (row.right - row.left) * 3 // 5

    def sample():
        assert D.DwmFlush() == 0, (label, 'DwmFlush failed')
        height = 181 if background is None else 12
        im = ImageGrab.grab((x, row.top, x + 32, row.top + height)).convert('RGB')
        if not all(lo == hi for lo, hi in im.crop((0, 5, 32, 12)).getextrema()):
            return None
        if background is not None:
            return im if im.getpixel((16, 8)) == background else None
        r, g, b = im.getpixel((16, 180))
        if r > 180 and g < 50 and b > 180:
            return im

    im = until(sample, f'{label}: synthetic video/title not visible')
    background = im.getpixel((16, 8))
    different = [sum(im.getpixel((col, y)) != background for col in range(im.width)) for y in range(5)]
    assert max(different) == 0, (label, 'stripe above title', different, im.getpixel((16, 0)), background)
    if resize_grip:
        point = (x & 65535) | (((row.top + 2) & 65535) << 16)
        assert U.SendMessageW(h, 0x84, 0, point) == 12, (label, 'top resize grip lost')
    return background


@contextmanager
def fixture(exe, clip, log_path):
    with log_path.open('w+b') as log:
        viewer = sp.Popen([str(exe), '--annexb', str(clip), '--display-output', '0',
                           '--seconds', '25', '--x', '90', '--y', '85', '--w', '720', '--h', '480'],
                          cwd=log_path.parent, stdout=log, stderr=log, creationflags=sp.CREATE_NO_WINDOW)
        try:
            h = until(lambda: next((h for h, p in root_windows() if p == viewer.pid), None), 'viewer window absent')
            yield h
        finally:
            if 'h' in locals() and (h, viewer.pid) in root_windows():
                U.PostMessageW(h, 0x10, 0, 0)
            elif viewer.poll() is None:
                viewer.terminate()
            try:
                viewer.wait(3)
            except sp.TimeoutExpired:
                viewer.kill()
                viewer.wait(3)
            log.seek(0)
            if viewer.returncode:
                print(log.read().decode('utf8', errors='replace')[-2300:])


def window_rect(h):
    r = w.RECT()
    assert U.GetWindowRect(h, c.byref(r))
    return r.left, r.top, r.right, r.bottom


def run(exe, ffmpeg, folder):
    clip = folder / 'stripe-fixture.h264'
    sp.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
            'color=c=0xff00ff:s=640x360:r=60', '-t', '30', '-c:v', 'libx264',
            '-threads', '1', '-preset', 'ultrafast', '-tune', 'zerolatency', '-f', 'h264', str(clip)],
           check=True, timeout=30)
    with fixture(exe, clip, folder / 'viewer.log') as h:
        bar = until(lambda: U.FindWindowExW(h, None, 'RTCDisplayTabs', None), 'custom title absent')
        # DwmGetWindowAttribute does not read back BORDER_COLOR on this build.
        # Require a successful setter in addition to the visual checks below.
        until(lambda: b'title: DWM border disabled' in (folder / 'viewer.log').read_bytes(),
              'DWM did not report disabling the viewer border')
        assert U.SetWindowPos(h, -1, 0, 0, 0, 0, 0x13)  # topmost, no activate/move/size
        background = check_edge(h, bar, 'initial')
        assert U.SetWindowPos(h, None, 94, 88, 683, 433, 0x14)  # no activate/z-order change
        check_edge(h, bar, 'resized', background)

        normal = window_rect(h)
        assert U.PostMessageW(h, WM_SYSCOMMAND, SC_MAXIMIZE, 0)
        until(lambda: U.IsZoomed(h) and window_rect(h) != normal, 'maximize did not complete')
        check_edge(h, bar, 'maximized', background, resize_grip=False)
        assert U.PostMessageW(h, WM_SYSCOMMAND, SC_RESTORE, 0)
        until(lambda: not U.IsZoomed(h) and window_rect(h) == normal, 'restore did not recover window bounds')
        check_edge(h, bar, 'restored from maximize', background)

        assert U.PostMessageW(h, 0x100, 0x7a, 0)  # F11, to the test window only
        until(lambda: not U.IsWindowVisible(bar) and window_rect(h) != normal, 'F11 did not enter fullscreen')
        assert U.PostMessageW(h, 0x100, 0x7a, 0)
        until(lambda: U.IsWindowVisible(bar) and window_rect(h) == normal, 'F11 did not restore title and bounds')
        check_edge(h, bar, 'after fullscreen', background)


    print('PASS title edge: initial, resized, maximized, restored, after fullscreen')
    print('PASS top resize grip in windowed states')


if __name__ == '__main__':
    U.SetProcessDpiAwarenessContext(-4)
    scratch = Path.home() / 'AppData/Local/hermes/cache/scratch'
    with TemporaryDirectory(dir=scratch) as tmp:
        run(Path(sys.argv[1]).resolve(), sys.argv[2], Path(tmp))
