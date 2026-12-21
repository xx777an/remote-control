"""Replay a distinguishable ordinary arrow and inspect the real Win32 cursor."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import time

from check_display_tabs import U, root_windows, msg, ROOT, OPENER, wait, DEC
from s52_cursor_probe import Cursor, system_shape

U.LoadCursorW.argtypes = [w.HINSTANCE, c.c_void_p]
U.LoadCursorW.restype = w.HANDLE
U.ClientToScreen.argtypes = [w.HWND, c.POINTER(w.POINT)]


def run(folder, exe):
    previous = w.POINT()
    U.GetCursorPos(c.byref(previous))
    local = U.LoadCursorW(None, 32512)
    sid = 0x2219
    n = 32
    rgba = bytes((31, 170, 255, 255)) * (n * n)
    shape = struct.pack('<IBIIHHHhhI', 0x43555253, 1, sid, 1, n, n, n * 4, 0, 0, len(rgba)) + rgba
    pos = lambda vis: struct.pack('<IBhhBI', 0x43555253, 2, 320, 260, vis, sid)
    viewer = h = None
    with socket.socket() as listener, (folder/'host.log').open('wb') as lh, (folder/'viewer.log').open('wb') as lv:
        listener.bind(('127.0.0.1', 0)); listener.listen(); listener.settimeout(8)
        addr = f'127.0.0.1:{listener.getsockname()[1]}'
        host = sp.Popen([sys.executable, '-u', 'tools/native_stream.py', '--warm-displays', '--encoder',
                         'spikes/005-video/cpp/vplenc/bin/vplenc-warm.exe', '--port', '28960', '--udp-port',
                         '28961', '--cursor-port', '0', '--output-file', str(folder/'output.txt'), '--log',
                         str(folder/'encoder')], cwd=ROOT, stdout=lh, stderr=lh, creationflags=sp.CREATE_NO_WINDOW)
        try:
            assert wait(lambda: OPENER.open('http://127.0.0.1:28960/outputs', timeout=.4).close() is None, 4)
            viewer = sp.Popen([str(exe), '--udp', '127.0.0.1:28961', '--cursor-host', addr, '--seconds',
                               '17', '--x', '170', '--y', '170', '--w', '720', '--h', '420', '--json',
                               str(folder/'viewer.json')], cwd=DEC.parent, stdout=lv, stderr=lv,
                              creationflags=sp.CREATE_NO_WINDOW)
            conn, _ = listener.accept()
            with conn:
                conn.sendall(shape + pos(1))
                h = wait(lambda: next((h for h, p in root_windows() if p == viewer.pid), None), 9)
                point = w.POINT(320, 200)
                assert U.ClientToScreen(h, c.byref(point))
                def cursor():
                    U.SetCursorPos(point.x, point.y)
                    assert U.GetAncestor(U.WindowFromPoint(point), 2) == h, 'viewer not under pointer'
                    assert U.PostMessageW(h, 0x20, h, 1)
                    time.sleep(.09)
                    ci = Cursor(c.sizeof(Cursor))
                    assert U.GetCursorInfo(c.byref(ci))
                    return ci.handle
                assert wait(lambda: (active if (active := cursor()) not in (None, local) else None), 4)
                active = cursor()
                assert active not in (None, local)
                conn.sendall(pos(0))
                time.sleep(.32)
                hidden = cursor()
            time.sleep(.32)
            reconnect = cursor()
            print(f'ordinary host shape={active:#x}, local arrow={local:#x}, hidden={hidden!r}, reconnect={reconnect!r}', flush=True)
            assert hidden == reconnect == active, 'viewer substituted the controller arrow'
            conn, _ = listener.accept()
            with conn:
                conn.sendall(shape + pos(0))
                assert U.PostMessageW(h, 0x100, 0x77, 0)   # F8 remote-position mode
                time.sleep(.3)
                assert not cursor(), 'local arrow leaked in remote-position mode'
            print('PASS: local-position mode retains host cursor; F8 still hides local cursor')
        finally:
            U.SetCursorPos(previous.x, previous.y)
            if h:
                msg(h, 0x10)
            if viewer:
                try: viewer.wait(timeout=4)
                except sp.TimeoutExpired: viewer.kill(); viewer.wait(timeout=3)
            sp.run(['taskkill.exe', '/PID', str(host.pid), '/T', '/F'], capture_output=True)
            host.wait(timeout=4)


if __name__ == '__main__':
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEC
    with TemporaryDirectory(dir=ROOT/'tmp/run', ignore_cleanup_errors=True) as tmp:
        run(Path(tmp), exe)
