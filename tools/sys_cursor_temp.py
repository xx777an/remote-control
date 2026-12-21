"""Temporarily replace the system ARROW with another standard cursor, then restore.

Exists because a stock Windows arrow is exactly the case the CURS protocol calls "pointer
default": the host legitimately sends DEFAULT and the client shows its own arrow, so there is
nothing to render. A custom scheme (the black arrow this box is meant to use) makes the host
send a real shape instead, and that is what has to be looked at.

    python tools/sys_cursor_temp.py --kind hand --seconds 25
    python tools/sys_cursor_temp.py --restore

The restore is SPI_SETCURSORS, which reloads the scheme from the registry, and it runs in a
finally block -- the arrow is never left replaced.
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import sys
import time

u = ctypes.WinDLL('user32', use_last_error=True)
SPI_SETCURSORS = 0x0057
IDC = {'arrow': 32512, 'ibeam': 32513, 'hand': 32649, 'sizewe': 32644, 'sizens': 32645}

ap = argparse.ArgumentParser()
ap.add_argument('--kind', default='hand', choices=sorted(IDC))
ap.add_argument('--seconds', type=float, default=20)
ap.add_argument('--restore', action='store_true')
a = ap.parse_args()


def restore():
    ok = u.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
    print('restore SPI_SETCURSORS ->', ok, flush=True)


if a.restore:
    restore()
    sys.exit(0)

src = u.LoadCursorW(None, ctypes.c_void_p(IDC[a.kind]))
u.CopyIcon.restype = wt.HANDLE
copy = u.CopyIcon(wt.HICON(src))
u.SetSystemCursor.restype = wt.BOOL
ok = u.SetSystemCursor(wt.HANDLE(copy), IDC['arrow'])
print('SetSystemCursor(arrow <- %s) -> %s err=%d' % (a.kind, ok, ctypes.get_last_error()), flush=True)
try:
    time.sleep(a.seconds)
finally:
    restore()
