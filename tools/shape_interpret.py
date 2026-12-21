"""Try byte interpretations of a CURS channel COLOR shape and render each one *through
Windows* (CreateIconIndirect + DrawIconEx) so the result can be compared with the ground truth
from tools/cursor_truth.py.

    python tools/shape_interpret.py out/rawshapes/shape_X.bin
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys

from PIL import Image

u = ctypes.WinDLL('user32', use_last_error=True)
g = ctypes.WinDLL('gdi32', use_last_error=True)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wt.DWORD), ('biWidth', wt.LONG), ('biHeight', wt.LONG),
                ('biPlanes', wt.WORD), ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
                ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', wt.LONG),
                ('biYPelsPerMeter', wt.LONG), ('biClrUsed', wt.DWORD), ('biClrImportant', wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wt.DWORD * 3)]


class ICONINFO(ctypes.Structure):
    _fields_ = [('fIcon', wt.BOOL), ('xHotspot', wt.DWORD), ('yHotspot', wt.DWORD),
                ('hbmMask', wt.HANDLE), ('hbmColor', wt.HANDLE)]


def dib32(w, h):
    dc = g.CreateCompatibleDC(None)
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bits = ctypes.c_void_p()
    g.CreateDIBSection.restype = wt.HANDLE
    bm = g.CreateDIBSection(dc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    return dc, bm, bits


def render(pixels, w, h, hot=(0, 0)):
    """pixels: list of (b,g,r,a) tuples -> HCURSOR -> DrawIconEx into a DIB -> PIL image"""
    dc, colbm, cbits = dib32(w, h)
    ctypes.memmove(cbits, bytes(b for px in pixels for b in px), w * h * 4)
    rowbytes = (w + 7) // 8
    mask = bytearray(b'\xff' * (rowbytes * h))
    for y in range(h):
        for x in range(w):
            if pixels[y * w + x][3]:
                mask[y * rowbytes + (x >> 3)] &= ~(0x80 >> (x & 7)) & 0xFF
    mk = g.CreateBitmap(w, h, 1, 1, bytes(mask))
    ii = ICONINFO(False, hot[0], hot[1], mk, colbm)
    u.CreateIconIndirect.restype = wt.HANDLE
    cur = u.CreateIconIndirect(ctypes.byref(ii))
    g.DeleteObject(wt.HGDIOBJ(mk))
    g.DeleteObject(wt.HGDIOBJ(colbm))
    g.DeleteDC(wt.HDC(dc))
    if not cur:
        return None, 'CreateIconIndirect failed %d' % ctypes.get_last_error()
    dc2, obm, obits = dib32(w, h)
    ctypes.memset(obits, 0, w * h * 4)
    old = g.SelectObject(wt.HDC(dc2), wt.HGDIOBJ(obm))
    ok = u.DrawIconEx(wt.HDC(dc2), 0, 0, wt.HICON(cur), w, h, 0, None, 3)
    g.SelectObject(wt.HDC(dc2), wt.HGDIOBJ(old))
    buf = ctypes.string_at(obits, w * h * 4)
    g.DeleteObject(wt.HGDIOBJ(obm))
    g.DeleteDC(wt.HDC(dc2))
    u.DestroyIcon(wt.HICON(cur))
    return Image.frombytes('RGBA', (w, h), buf, 'raw', 'BGRA'), ok


path = sys.argv[1]
raw = open(path, 'rb').read()
W = H = 48
pitch = 192
px = []
for y in range(H):
    for x in range(W):
        o = y * pitch + x * 4
        px.append(tuple(raw[o:o + 4]))

variants = {
    'as_BGRA': px,
    'as_RGBA': [(p[2], p[1], p[0], p[3]) for p in px],
    'BGRA_opaque': [(p[0], p[1], p[2], 255) for p in px],
    'as_ARGB': [(p[3], p[2], p[1], p[0]) for p in px],
}

S = 5
sheet = Image.new('RGB', (W * S * len(variants), H * S + 20), (60, 140, 60))
for i, (name, v) in enumerate(variants.items()):
    im, ok = render(v, W, H, (23, 23))
    print(name, 'draw', ok)
    if im is None:
        continue
    bg = Image.new('RGBA', im.size, (60, 160, 60, 255))
    bg.alpha_composite(im)
    sheet.paste(bg.convert('RGB').resize((W * S, H * S), Image.NEAREST), (i * W * S, 20))
    from PIL import ImageDraw
    ImageDraw.Draw(sheet).text((i * W * S + 4, 4), name, fill=(255, 255, 255))
out = os.path.join(os.path.dirname(path), 'interpret.png')
sheet.save(out)
print('wrote', out, sheet.size)
