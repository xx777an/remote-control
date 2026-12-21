"""Fit the CURS COLOR payload against the system cursor bitmap.

Renders the real cursor (GetCursorInfo -> DrawIconEx, 32bpp DIB) and the shape payload under
several byte interpretations, then reports which interpretation matches the real bitmap:

    python tools/shape_fit.py out/rawshapes/shape_X.bin 1174,639
"""
import ctypes
import ctypes.wintypes as wt
import itertools
import sys

import numpy as np
from PIL import Image

u = ctypes.WinDLL('user32', use_last_error=True)
g = ctypes.WinDLL('gdi32', use_last_error=True)
u.SetProcessDPIAware()


class BIH(ctypes.Structure):
    _fields_ = [('biSize', wt.DWORD), ('biWidth', wt.LONG), ('biHeight', wt.LONG),
                ('biPlanes', wt.WORD), ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
                ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', wt.LONG),
                ('biYPelsPerMeter', wt.LONG), ('biClrUsed', wt.DWORD), ('biClrImportant', wt.DWORD)]


class BI(ctypes.Structure):
    _fields_ = [('bmiHeader', BIH), ('bmiColors', wt.DWORD * 3)]


def dib(w, h):
    dc = g.CreateCompatibleDC(None)
    bi = BI()
    bi.bmiHeader.biSize = ctypes.sizeof(BIH)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bits = ctypes.c_void_p()
    g.CreateDIBSection.restype = wt.HANDLE
    bm = g.CreateDIBSection(wt.HDC(dc), ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    return dc, bm, bits


class CI(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('flags', wt.DWORD), ('hCursor', wt.HANDLE),
                ('ptScreenPos', wt.POINT)]


x, y = (int(v) for v in sys.argv[2].split(','))
u.SetCursorPos(x, y)
import time
time.sleep(0.4)
ci = CI(ctypes.sizeof(CI))
u.GetCursorInfo(ctypes.byref(ci))
W = H = 48
dc, bm, bits = dib(W, H)
ctypes.memset(bits, 0, W * H * 4)
old = g.SelectObject(wt.HDC(dc), wt.HGDIOBJ(bm))
u.DrawIconEx(wt.HDC(dc), 0, 0, wt.HICON(ci.hCursor), W, H, 0, None, 3)
g.SelectObject(wt.HDC(dc), wt.HGDIOBJ(old))
truth = np.frombuffer(ctypes.string_at(bits, W * H * 4), dtype=np.uint8).reshape(H, W, 4).copy()
g.DeleteObject(wt.HGDIOBJ(bm))
g.DeleteDC(wt.HDC(dc))
print('truth nonzero alpha pixels:', int((truth[:, :, 3] > 0).sum()), 'mean rgb',
      truth[:, :, :3].reshape(-1, 3).mean(0).round(1))

raw = open(sys.argv[1], 'rb').read()
shape = np.frombuffer(raw, dtype=np.uint8).reshape(H, 48 * 4)[:, :W * 4].reshape(H, W, 4)

best = None
for perm in itertools.permutations(range(4)):
    cand = shape[:, :, list(perm)]
    for premul in (False, True):
        c = cand.astype(np.int32)
        if premul:   # un-premultiply before comparing in straight space
            a = np.clip(c[:, :, 3:4], 1, 255)
            c = (c[:, :, :3] * 255 // a)
            c = np.concatenate([np.clip(c, 0, 255), cand[:, :, 3:4]], axis=2)
        t = truth.astype(np.int32)
        # compare alpha masks and luminance, which is what the eye sees
        amask = ((c[:, :, 3] > 0) == (t[:, :, 3] > 0)).mean()
        lum_c = c[:, :, :3].mean(2)
        lum_t = t[:, :, :3].mean(2)
        err = float(np.abs(lum_c - lum_t).mean())
        score = (1 - amask) * 1000 + err
        if best is None or score < best[0]:
            best = (score, perm, premul, amask, err)
print('best permutation', best[1], 'premultiplied=', best[2],
      'alpha-mask agreement=%.4f' % best[3], 'mean |lum diff|=%.1f' % best[4])

# side-by-side of truth and the shape read as BGRA (what the client assumes)
client = shape[:, :, [2, 1, 0, 3]]      # BGRA bytes -> RGBA for PIL
sheet = Image.new('RGB', (W * 2 * 6, H * 6 + 18), (60, 140, 60))
bg1 = Image.new('RGBA', (W, H), (60, 160, 60, 255))
bg1.alpha_composite(Image.frombytes('RGBA', (W, H), truth.tobytes()))
sheet.paste(bg1.convert('RGB').resize((W * 6, H * 6), Image.NEAREST), (0, 18))
bg2 = Image.new('RGBA', (W, H), (60, 160, 60, 255))
bg2.alpha_composite(Image.frombytes('RGBA', (W, H), client.tobytes()))
sheet.paste(bg2.convert('RGB').resize((W * 6, H * 6), Image.NEAREST), (W * 6, 18))
from PIL import ImageDraw
d = ImageDraw.Draw(sheet)
d.text((4, 4), 'GDI truth', fill=(255, 255, 255))
d.text((W * 6 + 4, 4), 'CURS shape as BGRA', fill=(255, 255, 255))
sheet.save('out/compare.png')
print('wrote out/compare.png')
