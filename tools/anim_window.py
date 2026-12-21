"""Show a window that moves as fast as the compositor allows.

Used to generate a high present rate on a specific display, so DXGI duplication can
be measured above 60 fps (a 16 ms WinForms timer tops out near 60).

    python anim_window.py --pos 2020,120 --size 900,620 --seconds 8
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import time

user32 = c.WinDLL('user32', use_last_error=True)
gdi32 = c.WinDLL('gdi32')
kernel32 = c.WinDLL('kernel32')

WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
SW_SHOW = 5
COLOR_WINDOW = 5
HWND_TOP = 0
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASSW(c.Structure):
    _fields_ = [('style', w.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', c.c_int),
                ('cbWndExtra', c.c_int), ('hInstance', w.HINSTANCE), ('hIcon', w.HICON),
                ('hCursor', w.HANDLE), ('hbrBackground', w.HBRUSH), ('lpszMenuName', w.LPCWSTR),
                ('lpszClassName', w.LPCWSTR)]


user32.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_int, c.c_int,
                                   c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
user32.CreateWindowExW.restype = w.HWND
user32.SetWindowPos.argtypes = (w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
user32.SetWindowPos.restype = w.BOOL
user32.RegisterClassW.argtypes = (c.POINTER(WNDCLASSW),)
user32.RegisterClassW.restype = w.ATOM
user32.DefWindowProcW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
user32.DefWindowProcW.restype = LRESULT
user32.BeginPaint.argtypes = (w.HWND, w.LPVOID)
user32.BeginPaint.restype = w.HDC
user32.EndPaint.argtypes = (w.HWND, w.LPVOID)
user32.DrawTextW.argtypes = (w.HDC, w.LPCWSTR, c.c_int, w.LPVOID, w.UINT)

user32.FillRect.argtypes = (w.HDC, w.LPVOID, w.HBRUSH)
user32.FillRect.restype = c.c_int
user32.GetClientRect.argtypes = (w.HWND, w.LPVOID)
gdi32.CreateSolidBrush.argtypes = (w.DWORD,)
gdi32.CreateSolidBrush.restype = w.HBRUSH
gdi32.DeleteObject.argtypes = (w.HGDIOBJ,)
gdi32.DeleteObject.restype = w.BOOL

_paint_count = [0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pos', default='2020,120')
    parser.add_argument('--size', default='900,620')
    parser.add_argument('--seconds', type=float, default=8.0)
    args = parser.parse_args()

    x, y = (int(part) for part in args.pos.split(','))
    width, height = (int(part) for part in args.size.split(','))
    kernel32.winmm if False else None
    c.WinDLL('winmm').timeBeginPeriod(1)

    def proc(hwnd, msg, wparam, lparam):
        if msg == 0x000F:                      # WM_PAINT
            ps = c.create_string_buffer(64)
            hdc = user32.BeginPaint(hwnd, ps)
            rect = w.RECT()
            user32.GetClientRect(hwnd, c.byref(rect))
            brush = gdi32.CreateSolidBrush(0x00203060 + (_paint_count[0] % 16) * 0x000A0400)
            user32.FillRect(hdc, c.byref(rect), brush)
            gdi32.DeleteObject(brush)
            text = 'frame %d' % _paint_count[0]
            user32.DrawTextW(hdc, text, -1, c.byref(rect), 0x00000001 | 0x00000004)
            user32.EndPaint(hwnd, ps)
            return 0
        if msg == 0x0010:                      # WM_CLOSE
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc_ref = WNDPROC(proc)
    klass = WNDCLASSW()
    klass.style = 0x0020                        # CS_OWNDC
    klass.lpfnWndProc = proc_ref
    klass.hInstance = kernel32.GetModuleHandleW(None)
    klass.hbrBackground = gdi32.GetStockObject(0)
    klass.lpszClassName = 'HermesAnimWindow'
    if not user32.RegisterClassW(c.byref(klass)):
        raise SystemExit('RegisterClass failed %d' % c.get_last_error())

    hwnd = user32.CreateWindowExW(0, 'HermesAnimWindow', 'Hermes Anim', WS_POPUP | WS_VISIBLE,
                                  x, y, width, height, None, None, klass.hInstance, None)
    if not hwnd:
        raise SystemExit('CreateWindowEx failed %d' % c.get_last_error())
    user32.ShowWindow(hwnd, SW_SHOW)

    deadline = time.perf_counter() + args.seconds
    offset = 0
    while time.perf_counter() < deadline:
        offset = (offset + 1) % 400
        user32.SetWindowPos(hwnd, HWND_TOP, x + offset, y, width, height,
                            SWP_NOZORDER | SWP_NOACTIVATE)
        _paint_count[0] += 1
        user32.InvalidateRect(hwnd, None, False)
        # pump messages without blocking
        msg = w.MSG()
        while user32.PeekMessageW(c.byref(msg), None, 0, 0, 1):
            user32.TranslateMessage(c.byref(msg))
            user32.DispatchMessageW(c.byref(msg))
        time.sleep(0.001)
    user32.DestroyWindow(hwnd)
    print('paints=%d' % _paint_count[0])


if __name__ == '__main__':
    main()
