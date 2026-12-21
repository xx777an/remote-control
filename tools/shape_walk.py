"""Walk the host pointer over places that make Windows change the CURSOR SHAPE, so the CURS
channel can be observed doing its job: arrow -> I-beam -> resize arrows -> hand -> arrow.

    python tools/shape_walk.py [--hold 1.5] [--link]

Each stop prints the *system's* answer (GetCursorInfo compared against LoadCursor of the
standard IDs), so the shape list is not just our own opinion; the client logs the shape_id /
type / size / hotspot and (--dump-shapes DIR) writes one PNG per shape.

Borders are found by asking Windows where the resize cursor actually is instead of assuming a
frame width; the hand is found by scanning a column through the page, which works with any
window position.
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import time

u = ctypes.WinDLL('user32', use_last_error=True)
u.SetProcessDPIAware()

IDC = {'ARROW': 32512, 'IBEAM': 32513, 'WAIT': 32514, 'CROSS': 32515, 'UPARROW': 32516,
       'SIZENWSE': 32642, 'SIZENESW': 32643, 'SIZEWE': 32644, 'SIZENS': 32645,
       'SIZEALL': 32646, 'HAND': 32649, 'NO': 32648, 'APPSTARTING': 32650, 'HELP': 32651}
H = {name: u.LoadCursorW(None, ctypes.c_void_p(v)) for name, v in IDC.items()}
NAME = {h: n for n, h in H.items()}


class CURSORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('flags', wt.DWORD), ('hCursor', wt.HANDLE),
                ('ptScreenPos', wt.POINT)]


def cursor():
    ci = CURSORINFO(ctypes.sizeof(CURSORINFO))
    u.GetCursorInfo(ctypes.byref(ci))
    return ci.hCursor


def cname(h):
    return NAME.get(h, 'other:%s' % h) if h else 'hidden'


def move(x, y, settle=0.02):
    u.SetCursorPos(int(x), int(y))
    time.sleep(settle)


def find_window(part):
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        n = u.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            if part.lower() in b.value.lower() and u.IsWindowVisible(h):
                found.append((h, b.value))
        return True

    u.EnumWindows(cb, 0)
    return found[0] if found else (None, None)


ap = argparse.ArgumentParser()
ap.add_argument('--hold', type=float, default=1.5)
ap.add_argument('--link', action='store_true', help='also hover a link in Edge (local html)')
ap.add_argument('--html', default='out/link.html')
a = ap.parse_args()

stops = []


def stop(name, x, y, note=''):
    move(x, y, 0.12)
    stops.append((name, int(x), int(y), note, cname(cursor())))


# ---------- notepad: I-beam + both resize borders -------------------------------------
hwnd, title = find_window('notepad')
if not hwnd:
    hwnd, title = find_window('\u8bb0\u4e8b\u672c')
if not hwnd:
    print('launching notepad')
    subprocess.Popen(['notepad.exe'])
    for _ in range(60):
        time.sleep(0.25)
        hwnd, title = find_window('notepad')
        if not hwnd:
            hwnd, title = find_window('\u8bb0\u4e8b\u672c')
        if hwnd:
            break
if not hwnd:
    print('no notepad window; aborting')
    sys.exit(2)
u.SetForegroundWindow(hwnd)
time.sleep(0.5)
r = wt.RECT()
u.GetWindowRect(hwnd, ctypes.byref(r))
cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
print('window %r %d,%d %dx%d' % (title, r.left, r.top, r.right - r.left, r.bottom - r.top))

stop('desktop-arrow', 6, 1070)                       # plain arrow -> host sends DEFAULT
stop('text-ibeam', cx, cy)                           # over the edit area

we = ns = None
for dx in range(0, 14):                              # left frame: where Windows says SIZEWE
    x = r.left + dx
    move(x, cy, 0.05)
    if cursor() == H['SIZEWE']:
        we = (x, cy)
        break
for dy in range(-6, 14):                             # bottom frame: SIZENS
    y = r.bottom + dy
    move(cx, y, 0.05)
    if cursor() == H['SIZENS']:
        ns = (cx, y)
        break
if we:
    stop('resize-we-left', we[0], we[1], 'windows says SIZEWE')
else:
    print('WARNING: no SIZEWE found on the left edge')
if ns:
    stop('resize-ns-bottom', ns[0], ns[1], 'windows says SIZENS')
else:
    print('WARNING: no SIZENS found on the bottom edge')

# ---------- a link in Edge ------------------------------------------------------------
if a.link:
    path = os.path.abspath(a.html)
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('<!doctype html><meta charset=utf-8><title>cursor link</title>'
                '<body style="margin:0;background:#eef">'
                '<a href="https://example.com" style="position:fixed;inset:0;display:block;'
                'font:42px sans-serif;color:#124">a link that fills the window</a></body>')
    print('opening', path)
    subprocess.Popen([r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                      '--new-window', 'file:///' + path.replace('\\', '/')])
    eh = None
    for _ in range(60):
        time.sleep(0.25)
        eh, et = find_window('cursor link')
        if eh:
            break
    if eh:
        u.SetForegroundWindow(eh)
        time.sleep(0.9)
        er = wt.RECT()
        u.GetWindowRect(eh, ctypes.byref(er))
        ex = (er.left + er.right) // 2
        print('edge window %d,%d %dx%d' % (er.left, er.top, er.right - er.left,
                                           er.bottom - er.top))
        for y in range(er.top + 120, er.bottom - 20, 30):
            move(ex, y, 0.04)
            if cursor() == H['HAND']:
                stop('link-hand', ex, y, 'windows says HAND')
                break
        else:
            print('WARNING: no HAND found in the page')
    else:
        print('WARNING: edge window not found')

# ---------- back to the desktop (arrow again) -----------------------------------------
stop('desktop-arrow-again', 6, 1070)

for name, x, y, note, hc in stops:
    print('%-20s at %4d,%4d  windows-cursor=%-8s %s' % (name, x, y, hc, note))
    move(x, y, 0.08)
    time.sleep(a.hold)
print('walk done (%d stops)' % len(stops))
