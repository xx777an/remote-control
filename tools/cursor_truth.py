"""Render the CURRENT system cursor exactly the way Windows does (GetCursorInfo -> DrawIconEx
into a 32bpp DIB) and save it as a PNG. Ground truth to compare the CURS channel payload
against -- if the channel bytes mean what we think, both images must match.

    python tools/cursor_truth.py out/truth.png [--at X,Y]
"""
import ctypes
import ctypes.wintypes as wt
import sys
import time

u = ctypes.WinDLL('user32', use_last_error=True)
g = ctypes.WinDLL('gdi32', use_last_error=True)
u.SetProcessDPIAware()

if '--at' in sys.argv:
    x, y = (int(v) for v in sys.argv[sys.argv.index('--at') + 1].split(','))
    u.SetCursorPos(x, y)
    time.sleep(0.4)

out = sys.argv[1] if len(sys.argv) > 1 else 'out/truth.png'


class CURSORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('flags', wt.DWORD), ('hCursor', wt.HANDLE),
                ('ptScreenPos', wt.POINT)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wt.DWORD), ('biWidth', wt.LONG), ('biHeight', wt.LONG),
                ('biPlanes', wt.WORD), ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
                ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', wt.LONG),
                ('biYPelsPerMeter', wt.LONG), ('biClrUsed', wt.DWORD), ('biClrImportant', wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wt.DWORD * 3)]


ci = CURSORINFO(ctypes.sizeof(CURSORINFO))
u.GetCursorInfo(ctypes.byref(ci))
print('cursor handle', ci.hCursor, 'flags', ci.flags, 'pos', ci.ptScreenPos.x, ci.ptScreenPos.y)
if not ci.hCursor:
    print('no cursor')
    sys.exit(1)

u.GetSystemMetrics.restype = ctypes.c_int
W = u.GetSystemMetrics(13) or 48     # SM_CXCURSOR
H = u.GetSystemMetrics(14) or 48     # SM_CYCURSOR
print('system cursor size', W, H)

hdc = g.CreateCompatibleDC(None)
bi = BITMAPINFO()
bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
bi.bmiHeader.biWidth = W
bi.bmiHeader.biHeight = -H   # top-down
bi.bmiHeader.biPlanes = 1
bi.bmiHeader.biBitCount = 32
bi.bmiHeader.biCompression = 0
bits = ctypes.c_void_p()
g.CreateDIBSection.restype = wt.HANDLE
dib = g.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
old = g.SelectObject(hdc, dib)
ctypes.memset(bits, 0, W * H * 4)
ok = u.DrawIconEx(hdc, 0, 0, wt.HICON(ci.hCursor), W, H, 0, None, 3)   # DI_NORMAL
print('DrawIconEx', ok, 'err', ctypes.get_last_error())
g.SelectObject(hdc, old)

buf = ctypes.string_at(bits, W * H * 4)
g.DeleteObject(dib)
g.DeleteDC(hdc)

from PIL import Image
im = Image.frombytes('RGBA', (W, H), buf, 'raw', 'BGRA')
im.save(out)
print('wrote', out)
for y in range(H // 2 - 3, H // 2 + 3):
    print(' '.join(buf[y * W * 4 + x * 4: y * W * 4 + x * 4 + 4].hex() for x in range(W // 2 - 6, W // 2 + 6)))
