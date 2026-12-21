"""Diagnose why DuplicateOutput returns E_ACCESSDENIED: display power vs session state.

    python -u wake_probe.py
"""
import ctypes as c
from ctypes import wintypes as w
import time

k = c.WinDLL('kernel32')
u = c.WinDLL('user32')

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 1, 2
WM_SYSCOMMAND, SC_MONITORPOWER = 0x0112, 0xF170


class LII(c.Structure):
    _fields_ = [('cbSize', c.c_uint32), ('dwTime', c.c_uint32)]


def idle_seconds():
    l = LII()
    l.cbSize = c.sizeof(LII)
    u.GetLastInputInfo(c.byref(l))
    return (k.GetTickCount() - l.dwTime) / 1000


def brightness():
    g = c.WinDLL('gdi32')
    hdc = u.GetDC(None)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, 128, 128)
    g.SelectObject(mdc, bmp)
    g.BitBlt(mdc, 0, 0, 128, 128, hdc, 0, 0, 0x00CC0020 | 0x40000000)

    class BIH(c.Structure):
        _fields_ = [('biSize', c.c_uint32), ('biWidth', c.c_long), ('biHeight', c.c_long),
                    ('biPlanes', c.c_uint16), ('biBitCount', c.c_uint16),
                    ('biCompression', c.c_uint32), ('biSizeImage', c.c_uint32),
                    ('biXPelsPerMeter', c.c_long), ('biYPelsPerMeter', c.c_long),
                    ('biClrUsed', c.c_uint32), ('biClrImportant', c.c_uint32)]

    b = BIH()
    b.biSize = c.sizeof(BIH)
    b.biWidth, b.biHeight, b.biPlanes, b.biBitCount = 128, -128, 1, 32
    buf = c.create_string_buffer(128 * 128 * 4)
    g.GetDIBits(mdc, bmp, 0, 128, buf, c.byref(b), 0)
    return round(sum(buf.raw) / len(buf.raw), 2)


class MouseInput(c.Structure):
    _fields_ = [('dx', c.c_long), ('dy', c.c_long), ('mouseData', c.c_uint32),
                ('flags', c.c_uint32), ('time', c.c_uint32), ('extra', c.c_void_p)]


class Input(c.Structure):
    _anonymous_ = ('mi',)
    _fields_ = [('type', c.c_uint32), ('mi', MouseInput)]


def jiggle():
    u.SendInput.argtypes = (c.c_uint32, c.POINTER(Input), c.c_int)
    u.SendInput.restype = c.c_uint32
    items = (Input * 2)()
    for i, (dx, dy) in enumerate(((8, 0), (-8, 0))):
        items[i].type = 0
        items[i].mi = MouseInput(dx, dy, 0, 0x0001, 0, None)   # MOUSEEVENTF_MOVE
    sent = u.SendInput(2, items, c.sizeof(Input))
    return sent, c.get_last_error()


def try_dup(label):
    from pipeline_spike import Duplicator, DxgiError
    try:
        d = Duplicator()
        frame = d.grab(700)
        print('%s: dup OK %s frame=%s' % (label, d.output_name, bool(frame)))
        d.close()
        return True
    except DxgiError as error:
        print('%s: dup FAIL %s' % (label, error))
        return False


def wake_display(settle=2.0):
    """Power the display on and clear the idle timer; returns (idle_before, idle_after)."""
    before = idle_seconds()
    jiggle()
    # PostMessage, not SendMessage: HWND_BROADCAST + SendMessage blocks until every
    # top-level window has processed the message, so one hung window hangs the caller.
    u.PostMessageW(w.HWND(0xffff), WM_SYSCOMMAND, SC_MONITORPOWER, 0xFFFFFFFF)
    k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    time.sleep(settle)
    return before, idle_seconds()


def main():
    print('idle_s', idle_seconds(), 'brightness', brightness())
    print('sendinput', jiggle())
    print('monitor on', u.SendMessageW(w.HWND(0xffff), WM_SYSCOMMAND, SC_MONITORPOWER, 0xFFFFFFFF))
    print('exec state', hex(k.SetThreadExecutionState(
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) & 0xffffffff))
    time.sleep(2)
    print('idle_s', idle_seconds())
    try_dup('after wake')
    time.sleep(1)
    print('monitor off', u.SendMessageW(w.HWND(0xffff), WM_SYSCOMMAND, SC_MONITORPOWER, 0xFFFFFFFE))
    time.sleep(2)
    try_dup('after off')
    print('monitor on', u.SendMessageW(w.HWND(0xffff), WM_SYSCOMMAND, SC_MONITORPOWER, 0xFFFFFFFF))
    time.sleep(2)
    try_dup('after on again')
    k.SetThreadExecutionState(ES_CONTINUOUS)


if __name__ == '__main__':
    main()
