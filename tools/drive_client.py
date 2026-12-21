"""Drive the remote client window with real input, so the client's own hotkeys and mouse path are
exercised exactly as a user would (no PostMessage shortcuts).

    python tools/drive_client.py --title "vpldec S4.2" focus key f9 path key f8 key esc

Actions, executed left to right:
    focus          bring the window to the foreground (AttachThreadInput + SetForegroundWindow)
    key <name>     real keypress: f8 f9 esc a 1 ... (SendInput, delivered to the focused window)
    path [n] [px]  scripted mouse path: n moves of px client pixels right, 20 ms apart
    click x y      real left click at client pixel (x, y)
    settle s       sleep s seconds
    cursor         print the current screen cursor position
"""
import ctypes
import ctypes.wintypes as wt
import sys
import time

u = ctypes.WinDLL('user32', use_last_error=True)
k32 = ctypes.WinDLL('kernel32', use_last_error=True)


class MI(ctypes.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('mouseData', wt.DWORD), ('dwFlags', wt.DWORD),
                ('time', wt.DWORD), ('dwExtraInfo', ctypes.c_void_p)]


class KI(ctypes.Structure):
    _fields_ = [('wVk', wt.WORD), ('wScan', wt.WORD), ('dwFlags', wt.DWORD), ('time', wt.DWORD),
                ('dwExtraInfo', ctypes.c_void_p)]


class _U(ctypes.Union):
    _fields_ = [('mi', MI), ('ki', KI)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', wt.DWORD), ('u', _U)]


u.SendInput.argtypes = (wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
u.SendInput.restype = wt.UINT

KEYS = {'f8': 0x77, 'f9': 0x78, 'esc': 0x1B, 'escape': 0x1B, 'enter': 0x0D, 'space': 0x20,
        'a': 0x41, '1': 0x31, 'q': 0x51, 'shift': 0x10, 'alt': 0x12, 'ctrl': 0x11}

EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x77, 0x78}


def find_window(title_part):
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        n = u.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            if title_part.lower() in b.value.lower() and u.IsWindowVisible(h):
                found.append((h, b.value))
        return True

    u.EnumWindows(cb, 0)
    return found[0] if found else (None, None)


def focus(hwnd):
    fg = u.GetForegroundWindow()
    if fg == hwnd:
        print('focus: already foreground')
        return True
    fg_tid = u.GetWindowThreadProcessId(fg, None)
    my_tid = k32.GetCurrentThreadId()
    u.AttachThreadInput(my_tid, fg_tid, True)
    u.BringWindowToTop(hwnd)
    ok = u.SetForegroundWindow(hwnd)
    u.SetFocus(hwnd)
    u.AttachThreadInput(my_tid, fg_tid, False)
    time.sleep(0.15)
    good = u.GetForegroundWindow() == hwnd
    print('focus: SetForegroundWindow=%d foreground_match=%s' % (ok, good))
    return good


def key(vk):
    for up in (False, True):
        it = INPUT(type=1)
        flags = (0x0002 if up else 0) | (0x0001 if vk in EXTENDED else 0)
        it.u.ki = KI(vk, 0, flags, 0, None)
        u.SendInput(1, ctypes.byref(it), ctypes.sizeof(INPUT))
        time.sleep(0.02)
    print('key: vk=0x%02X sent' % vk)


def click(hwnd, cx, cy):
    p = wt.POINT(cx, cy)
    u.ClientToScreen(hwnd, ctypes.byref(p))
    u.SetCursorPos(p.x, p.y)
    time.sleep(0.08)
    for down in (True, False):
        it = INPUT(type=0)
        it.u.mi = MI(0, 0, 0, 0x0002 if down else 0x0004, 0, None)
        u.SendInput(1, ctypes.byref(it), ctypes.sizeof(INPUT))
        time.sleep(0.03)
    print('click: client=(%d,%d) screen=(%d,%d)' % (cx, cy, p.x, p.y))


def path(hwnd, n, px):
    r = wt.RECT()
    u.GetClientRect(hwnd, ctypes.byref(r))
    c = wt.POINT((r.right - r.left) // 2, (r.bottom - r.top) // 2)
    u.ClientToScreen(hwnd, ctypes.byref(c))
    print('path: centre screen=(%d,%d) %d moves of %+d px' % (c.x, c.y, n, px))
    for i in range(n):
        u.SetCursorPos(c.x + px, c.y)
        time.sleep(0.02)
    print('path: done')


def cursor():
    p = wt.POINT()
    u.GetCursorPos(ctypes.byref(p))
    print('cursor: (%d,%d)' % (p.x, p.y))


def main():
    args = sys.argv[1:]
    title = 'vpldec S4.2'
    if '--title' in args:
        i = args.index('--title')
        title = args[i + 1]
        del args[i:i + 2]
    hwnd, name = find_window(title)
    if not hwnd:
        print('window %r not found' % title)
        return 2
    print('window: %r hwnd=%d' % (name, hwnd))
    focus(hwnd)
    i = 0
    while i < len(args):
        a = args[i]
        if a == 'focus':
            focus(hwnd)
        elif a == 'key':
            name = args[i + 1].lower()
            key(KEYS.get(name, int(name, 0) if name.startswith('0x') else 0))
            i += 1
        elif a == 'path':
            n, px = 10, 4
            j = i + 1
            if j < len(args) and args[j].lstrip('-').isdigit():
                n = int(args[j]); j += 1
                if j < len(args) and args[j].lstrip('-').isdigit():
                    px = int(args[j]); j += 1
                i = j - 1
            path(hwnd, n, px)
        elif a == 'click':
            click(hwnd, int(args[i + 1]), int(args[i + 2]))
            i += 2
        elif a == 'settle':
            time.sleep(float(args[i + 1]))
            i += 1
        elif a == 'cursor':
            cursor()
        else:
            print('unknown action %r' % a)
            return 2
        i += 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
