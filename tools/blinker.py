"""A 40x40 flickering window in the corner of the primary screen.

DXGI Desktop Duplication only delivers a frame when the desktop changes, so a
fully idle desktop starves the whole pipeline (no AUs, black client).  Toggling
this dot 20x per second keeps fresh frames flowing for a few kilobytes each.
"""
import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

user32.DefWindowProcW.restype = ctypes.c_longlong
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_longlong, ctypes.c_longlong]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.BeginPaint.restype = wintypes.HDC
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]

SIZE = 40
WM_DESTROY, WM_PAINT, WM_TIMER, WM_CLOSE = 0x0002, 0x000F, 0x0113, 0x0010
WS_POPUP, WS_VISIBLE, WS_EX_TOPMOST, WS_EX_TOOLWINDOW = 0x80000000, 0x10000000, 0x8, 0x80

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


state = {'on': False}


def proc(hwnd, msg, wp, lp):
    if msg == WM_TIMER:
        state['on'] = not state['on']
        user32.InvalidateRect(hwnd, None, True)
        return 0
    if msg == WM_PAINT:
        ps = ctypes.create_string_buffer(72)
        hdc = user32.BeginPaint(hwnd, ps)
        r = RECT(0, 0, SIZE, SIZE)
        brush = gdi32.CreateSolidBrush(0x0000FF if state['on'] else 0x101010)
        user32.FillRect(hdc, ctypes.byref(r), brush)
        gdi32.DeleteObject(brush)
        user32.EndPaint(hwnd, ps)
        return 0
    if msg in (WM_CLOSE, WM_DESTROY):
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wp, lp)


_keep = []


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    x = int(sys.argv[1]) if len(sys.argv) > 1 else 1880
    y = int(sys.argv[2]) if len(sys.argv) > 2 else 1040
    hinst = kernel32.GetModuleHandleW(None)
    cls = WNDCLASSW()
    cls.lpfnWndProc = WNDPROC(proc)
    _keep.append(cls.lpfnWndProc)
    cls.hInstance = hinst
    cls.lpszClassName = "S42Blinker"
    user32.RegisterClassW(ctypes.byref(cls))
    hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "S42Blinker", "blink",
                                  WS_POPUP | WS_VISIBLE, x, y, SIZE, SIZE,
                                  None, None, hinst, None)
    print('blinker hwnd=%d at %d,%d' % (hwnd or 0, x, y), flush=True)
    user32.SetTimer(hwnd, 1, 50, None)
    msg = ctypes.create_string_buffer(64)
    while user32.GetMessageW(msg, None, 0, 0) > 0:
        user32.TranslateMessage(msg)
        user32.DispatchMessageW(msg)
    return 0


if __name__ == '__main__':
    sys.exit(main())
