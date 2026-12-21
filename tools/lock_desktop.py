"""Winlogon/secure-desktop helpers for the SYSTEM service path.

Designed to run as a SYSTEM process inside the active console session (launched by
RtcSystemService). A thread can attach to the current input desktop (Winlogon on the
lock screen) and then:
  * capture the screen with GDI BitBlt + GetDIBits (DXGI Desktop Duplication returns
    no frames on the secure desktop, while GDI does);
  * inject mouse/keyboard input with SendInput on that same desktop.

Nothing here authenticates a remote peer; callers must only use it after the existing
device-code/password/TLS authorization gate has admitted a session.
"""
import ctypes as c
import ctypes.wintypes as w
import time

u = c.WinDLL('user32', use_last_error=True)
k = c.WinDLL('kernel32', use_last_error=True)
g = c.WinDLL('gdi32', use_last_error=True)

DESKTOP_ACCESS = (0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010)
u.OpenInputDesktop.restype = w.HANDLE
u.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
u.SetThreadDesktop.argtypes = [w.HANDLE]
u.GetThreadDesktop.restype = w.HANDLE
u.GetThreadDesktop.argtypes = [w.DWORD]
u.GetProcessWindowStation.restype = w.HANDLE
u.GetUserObjectInformationW.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
u.GetDC.restype = w.HDC
u.GetDC.argtypes = [w.HWND]
u.ReleaseDC.argtypes = [w.HWND, w.HDC]
u.GetSystemMetrics.restype = c.c_int
u.GetSystemMetrics.argtypes = [c.c_int]
u.GetCursorPos.argtypes = [c.POINTER(w.POINT)]

g.CreateCompatibleDC.restype = w.HDC
g.CreateCompatibleDC.argtypes = [w.HDC]
g.DeleteDC.argtypes = [w.HDC]
g.CreateCompatibleBitmap.restype = w.HBITMAP
g.CreateCompatibleBitmap.argtypes = [w.HDC, c.c_int, c.c_int]
g.DeleteObject.argtypes = [w.HANDLE]
g.SelectObject.restype = w.HGDIOBJ
g.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
g.BitBlt.argtypes = [w.HDC, c.c_int, c.c_int, c.c_int, c.c_int, w.HDC, c.c_int, c.c_int, w.DWORD]


class BITMAPINFOHEADER(c.Structure):
    _fields_ = [('biSize', w.DWORD), ('biWidth', w.LONG), ('biHeight', w.LONG),
                ('biPlanes', w.WORD), ('biBitCount', w.WORD), ('biCompression', w.DWORD),
                ('biSizeImage', w.DWORD), ('biXPelsPerMeter', w.LONG), ('biYPelsPerMeter', w.LONG),
                ('biClrUsed', w.DWORD), ('biClrImportant', w.DWORD)]


g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, c.c_void_p,
                        c.POINTER(BITMAPINFOHEADER), w.UINT]
g.GetDIBits.restype = c.c_int


class _MouseInput(c.Structure):
    _fields_ = [('dx', w.LONG), ('dy', w.LONG), ('mouseData', w.DWORD),
                ('flags', w.DWORD), ('time', w.DWORD), ('extra', c.c_void_p)]


class _KeybdInput(c.Structure):
    _fields_ = [('wVk', w.WORD), ('wScan', w.WORD), ('dwFlags', w.DWORD),
                ('time', w.DWORD), ('extra', c.c_void_p)]


class _InputUnion(c.Union):
    _fields_ = [('mi', _MouseInput), ('ki', _KeybdInput), ('pad', c.c_byte * 32)]


class _Input(c.Structure):
    _fields_ = [('type', w.DWORD), ('u', _InputUnion)]


u.SendInput.argtypes = [w.UINT, c.POINTER(_Input), c.c_int]
u.SendInput.restype = w.UINT


def object_name(handle):
    if not handle:
        return ''
    buf = c.create_unicode_buffer(256)
    need = w.DWORD()
    if not u.GetUserObjectInformationW(handle, 2, buf, c.sizeof(buf), c.byref(need)):
        return ''
    return buf.value


def input_desktop_name():
    hd = u.OpenInputDesktop(0, False, DESKTOP_ACCESS)
    if not hd:
        return None
    try:
        return object_name(hd)
    finally:
        u.CloseDesktop(hd)


class OnInputDesktop:
    """Attach the calling thread to the current input desktop.

    Enter with a thread that has not created windows/hooks yet (a fresh capture/input
    worker thread). Restores the previous desktop on exit if requested.
    """
    def __init__(self, restore=False):
        self.restore = restore
        self.handle = None
        self.old = None
        self.name = None

    def __enter__(self):
        self.old = u.GetThreadDesktop(k.GetCurrentThreadId())
        self.handle = u.OpenInputDesktop(0, False, DESKTOP_ACCESS)
        if not self.handle:
            raise OSError(c.get_last_error(), 'OpenInputDesktop')
        self.name = object_name(self.handle)
        if not u.SetThreadDesktop(self.handle):
            err = c.get_last_error()
            u.CloseDesktop(self.handle)
            self.handle = None
            raise OSError(err, 'SetThreadDesktop')
        return self

    def __exit__(self, *exc):
        if self.handle:
            u.CloseDesktop(self.handle)
            self.handle = None
        if self.restore and self.old:
            try:
                u.SetThreadDesktop(self.old)
            except Exception:
                pass


def _screen_size():
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def capture_bgra():
    """Return dict(width,height,pitch,buffer) for the current thread's desktop."""
    width, height = _screen_size()
    screen_dc = u.GetDC(None)
    if not screen_dc:
        raise OSError(c.get_last_error(), 'GetDC')
    mem_dc = None
    bmp = None
    try:
        mem_dc = g.CreateCompatibleDC(screen_dc)
        bmp = g.CreateCompatibleBitmap(screen_dc, width, height)
        if not mem_dc or not bmp:
            raise OSError(c.get_last_error(), 'CreateCompatibleBitmap')
        old = g.SelectObject(mem_dc, bmp)
        try:
            if not g.BitBlt(mem_dc, 0, 0, width, height, screen_dc, 0, 0, 0x00CC0020 | 0x40000000):
                raise OSError(c.get_last_error(), 'BitBlt')
            bmi = BITMAPINFOHEADER()
            bmi.biSize = c.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0
            buf = c.create_string_buffer(width * height * 4)
            got = g.GetDIBits(mem_dc, bmp, 0, height, buf, c.byref(bmi), 0)
            if got != height:
                raise OSError(c.get_last_error() or 5, 'GetDIBits %s' % got)
            return {'width': width, 'height': height, 'pitch': width * 4, 'buffer': buf.raw}
        finally:
            g.SelectObject(mem_dc, old)
    finally:
        if bmp:
            g.DeleteObject(bmp)
        if mem_dc:
            g.DeleteDC(mem_dc)
        u.ReleaseDC(None, screen_dc)


def save_bmp(path, frame):
    import struct
    width, height, data = frame['width'], frame['height'], frame['buffer']
    header = (b'BM' + struct.pack('<IHHI', 54 + len(data), 0, 0, 54) +
              struct.pack('<IiiHHIIiiII', 40, width, -height, 1, 32, 0, len(data), 0, 0, 0, 0))
    with open(path, 'wb') as f:
        f.write(header)
        f.write(data)


def mean_luma(frame):
    data = frame['buffer']
    width, height, pitch = frame['width'], frame['height'], frame['pitch']
    total = n = 0
    for y in range(0, height, 16):
        row = y * pitch
        for x in range(0, width, 16):
            o = row + x * 4
            total += data[o] + data[o + 1] + data[o + 2]
            n += 1
    return total / (3.0 * max(1, n))


def send_relative_mouse(dx, dy):
    items = (_Input * 2)()
    for i, (x, y) in enumerate(((dx, dy), (-max(1, abs(dx) // 4) if dx else 0,
                                            -max(1, abs(dy) // 4) if dy else 0))):
        items[i].type = 0
        items[i].u.mi = _MouseInput(x, y, 0, 0x0001, 0, None)
    sent = u.SendInput(2, items, c.sizeof(_Input))
    return int(sent)


def send_key(vk, down=True, up=True):
    seq = []
    if down:
        seq.append((vk, 0))
    if up:
        seq.append((vk, 0x0002))
    items = (_Input * len(seq))()
    for i, (v, flags) in enumerate(seq):
        items[i].type = 1
        items[i].u.ki = _KeybdInput(v, 0, flags, 0, None)
    return int(u.SendInput(len(seq), items, c.sizeof(_Input)))


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='')
    ap.add_argument('--frames', type=int, default=1)
    args = ap.parse_args()
    with OnInputDesktop() as d:
        t0 = time.perf_counter()
        last = None
        for _ in range(args.frames):
            last = capture_bgra()
            time.sleep(max(0, 0.033 - (time.perf_counter() - t0))) if args.frames > 1 else None
        dt = time.perf_counter() - t0
        print('desktop=%s size=%sx%s mean=%.2f frames=%d fps=%.1f' % (
            d.name, last['width'], last['height'], mean_luma(last), args.frames, args.frames / dt))
        if args.out:
            save_bmp(args.out, last)
