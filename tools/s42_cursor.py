"""S4.2 cursor-latency driver: move the real system pointer across a target window rectangle.

The client composites its own cursor sprite and timestamps "WM_MOUSEMOVE received -> frame presented",
so the only thing this script has to do is generate genuine pointer motion over the client window.
Absolute SendInput is used because the window sits on a secondary output.

Usage: python tools/s42_cursor.py --rect 1980,40,1280,720 --seconds 20 [--hz 120]
"""
import argparse, ctypes, time
from ctypes import wintypes as wt

ap = argparse.ArgumentParser()
ap.add_argument('--rect', default='1980,40,1280,720', help='window client rect x,y,w,h on the virtual desktop')
ap.add_argument('--seconds', type=float, default=20)
ap.add_argument('--hz', type=float, default=120)
a = ap.parse_args()
x, y, w, h = (int(v) for v in a.rect.split(','))

u = ctypes.windll.user32
u.SetProcessDPIAware()
VX, VY = u.GetSystemMetrics(76), u.GetSystemMetrics(77)   # SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN
VW, VH = u.GetSystemMetrics(78), u.GetSystemMetrics(79)   # SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('mouseData', wt.DWORD),
                ('dwFlags', wt.DWORD), ('time', wt.DWORD), ('dwExtraInfo', ctypes.POINTER(wt.ULONG))]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [('mi', MOUSEINPUT)]

    _anonymous_ = ('u',)
    _fields_ = [('type', wt.DWORD), ('u', _U)]


MOVE, ABSOLUTE = 0x0001, 0x8000
u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
u.SendInput.restype = wt.UINT


def move_to(sx, sy):
    nx = int(round((sx - VX) * 65535 / max(1, VW - 1)))
    ny = int(round((sy - VY) * 65535 / max(1, VH - 1)))
    inp = INPUT(type=0, mi=MOUSEINPUT(nx, ny, 0, MOVE | ABSOLUTE, 0, None))
    u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


t0 = time.time()
period = 1.0 / a.hz
i = 0
sent = 0
# SetCursorPos is used instead of absolute SendInput: with two monitors the absolute mapping in
# SendInput came out halved on x (2500 -> 1250), which silently parks the pointer off-target.
u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
while time.time() - t0 < a.seconds:
    # zigzag + slow vertical drift so consecutive moves never repeat a coordinate
    fx = (i * 0.037) % 1.0
    fy = (0.5 + 0.42 * __import__('math').sin(i * 0.09)) % 1.0
    u.SetCursorPos(x + int(fx * (w - 8)) + 4, y + int(fy * (h - 8)) + 4)
    sent += 1
    i += 1
    time.sleep(period)
print('cursor moves sent:', sent, 'over %.1fs' % (time.time() - t0))
