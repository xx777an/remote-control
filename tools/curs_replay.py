"""Minimal CURS server: replay a recorded shape and follow the live pointer position.

Used to exercise the *client* on a single machine. A stock Windows arrow is exactly the
protocol's "pointer default" case, so a real host correctly sends DEFAULT and the client has
nothing to draw; with this stand-in the client still receives a real recorded shape
(tools/cursor_probe.py --save) and a POS stream that matches the local pointer, which is what
a host on a second machine sends.

    python tools/curs_replay.py --shape out/rawshapes/shape_X.bin --type 1 --hot 23,23 \
           --port 8852 --seconds 60 [--visible 0] [--default-after 20]
"""
import argparse
import ctypes
import socket
import struct
import threading
import time

u = ctypes.WinDLL('user32', use_last_error=True)
MAGIC = 0x43555253
DEFAULT_ID = 0x44454654

ap = argparse.ArgumentParser()
ap.add_argument('--port', type=int, default=8852)
ap.add_argument('--shape', default='')
ap.add_argument('--type', type=int, default=1, help='1=COLOR 2=MONOCHROME 3=MASKED_COLOR')
ap.add_argument('--w', type=int, default=48)
ap.add_argument('--h', type=int, default=48)
ap.add_argument('--pitch', type=int, default=192)
ap.add_argument('--hot', default='0,0')
ap.add_argument('--seconds', type=float, default=60)
ap.add_argument('--visible', type=int, default=1)
ap.add_argument('--default-after', type=float, default=0,
                help='after N seconds send DEFAULT instead (to test the fallback)')
ap.add_argument('--hide-after', type=float, default=0,
                help='after N seconds send visible=0 (to test the hidden pointer)')
ap.add_argument('--client-rect', default='',
                help='x,y,w,h of the client window on screen: report the position a host on '
                     'another machine would (the video pixel under the local pointer)')
ap.add_argument('--video', default='1920x1080')
a = ap.parse_args()

data = open(a.shape, 'rb').read() if a.shape else b''
hx, hy = (int(v) for v in a.hot.split(','))
sid = 2166136261
for b in struct.pack('<III', a.type, a.w, a.h) + data:
    sid = ((sid ^ b) * 16777619) & 0xFFFFFFFF
sid = sid or 1


class POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


CR = [int(v) for v in a.client_rect.split(',')] if a.client_rect else None
VW, VH = (int(v) for v in a.video.lower().split('x'))


def pos():
    p = POINT()
    u.GetCursorPos(ctypes.byref(p))
    if CR:
        # same machine: translate our screen pointer into the video coordinate a second-machine
        # host would report, so the client's letterbox mapping lands back on the local pointer
        cx, cy = p.x - CR[0], p.y - CR[1]
        return int(cx * VW / CR[2]), int(cy * VH / CR[3])
    return p.x, p.y


def shape_msg():
    if not data:
        return struct.pack('<IBII', MAGIC, 4, DEFAULT_ID, 0)[:13]
    return (struct.pack('<IBIIHHHhhI', MAGIC, 1, sid, a.type, a.w, a.h, a.pitch, hx, hy, len(data))
            + data)


def serve(conn):
    t0 = time.time()
    mode = 'shape'
    if data:
        conn.sendall(shape_msg())
    last = 0
    try:
        while time.time() - t0 < a.seconds:
            el = time.time() - t0
            if a.default_after and el > a.default_after and mode != 'default':
                mode = 'default'
                conn.sendall(struct.pack('<IBI', MAGIC, 4, DEFAULT_ID))
                print('-> DEFAULT (%.1fs)' % el, flush=True)
            if a.hide_after and el > a.hide_after and mode != 'hidden':
                mode = 'hidden'
                print('-> visible=0 (%.1fs)' % el, flush=True)
            x, y = pos()
            vis = 0 if mode == 'hidden' else 1
            conn.sendall(struct.pack('<IBHHBI', MAGIC, 2, x, y, vis, sid))
            last += 1
            time.sleep(0.008)
    except OSError:
        pass
    finally:
        conn.close()
        print('client gone after %d POS' % last, flush=True)


srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(('0.0.0.0', a.port))
srv.listen(2)
print('curs replay on %d: shape=%s id=%08X type=%d %dx%d hot=%d,%d bytes=%d' %
      (a.port, a.shape or '(none)', sid, a.type, a.w, a.h, hx, hy, len(data)), flush=True)
while True:
    c, addr = srv.accept()
    print('client', addr, flush=True)
    threading.Thread(target=serve, args=(c,), daemon=True).start()
