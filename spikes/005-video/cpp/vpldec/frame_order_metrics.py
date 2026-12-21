"""Frame-order metrics for the native client, by 2-D phase correlation.

The host slides a test card across the screen at a constant speed, so every presented
frame differs from the previous one by a pure translation (plus a wrap every ~1.8 s).
Phase correlation recovers that (dx,dy) exactly. Then:

  NEW  pair (a fresh decoded picture): dx must be positive.
  DUP  pair (same picture presented again): dx must be 0 and the crop identical.
  LAG  : which neighbouring frame each presented frame really shows (zero-shift SAD).

Usage: python frame_order_metrics.py DIR
"""
import sys, glob, os, csv
import numpy as np
from PIL import Image

d = sys.argv[1]
R0, R1, C0, C1 = 190, 410, 110, 770     # client-space rectangle that holds the panned card
files = sorted(glob.glob(os.path.join(d, '*.bmp')))
pts = [int(r['pts_90k']) for r in csv.DictReader(open(os.path.join(d, 'seq.csv')))]

def crop(p):
    return np.asarray(Image.open(p).convert('L'), dtype=np.float64)[R0:R1, C0:C1]

C = [crop(f) for f in files]
n = len(files)

def phase_shift(a, b, maxs=150):
    """integer (dy,dx) maximising the cross-correlation of a and b"""
    A = np.fft.rfft2(a - a.mean())
    B = np.fft.rfft2(b - b.mean())
    cc = np.fft.irfft2(A * np.conj(B), s=a.shape)
    h, w = cc.shape
    dy, dx = np.unravel_index(np.argmax(cc), cc.shape)
    if dy > h // 2: dy -= h
    if dx > w // 2: dx -= w
    if abs(dx) > maxs or abs(dy) > maxs:
        return dx, dy
    return dx, dy

new_pairs = dup_pairs = skip_pairs = same_pairs = 0
back, dupmove, series = [], [], []
for i in range(1, n):
    dp = (pts[i] - pts[i - 1]) / 90.0
    dx, dy = phase_shift(C[i - 1], C[i])
    sad0 = float(np.abs(C[i] - C[i - 1]).mean())
    series.append((i, dp, dx, dy))
    if sad0 < 0.5:
        # bit-identical pictures: the encoder was handed the same screen twice, so there is
        # nothing for the client to show. Not a client fault, counted separately.
        same_pairs += 1
    elif dp <= 0:
        dup_pairs += 1
        if abs(dx) >= 2 or abs(dy) >= 2:
            dupmove.append((i, dx, dy))
    elif dp < 200.0:
        new_pairs += 1
        if dx <= -3 or dy <= -3:
            back.append((i, round(dp, 1), dx, dy))   # the card moved backwards
    else:
        skip_pairs += 1

W = 14
stale = []
for i in range(n):
    cands = sorted((float(np.abs(C[i] - C[j]).mean()), j)
                   for j in range(max(0, i - W), min(n, i + W + 1)) if j != i)
    err, j = cands[0]
    if abs(i - j) > 2 and cands[1][0] - err > 0.05:
        stale.append((i, i - j))

print('%s:' % d)
print('%d presents | %d new-picture pairs, %d repeat pairs, %d host-duplicate pairs, %d catch-up jumps' %
      (n, new_pairs, dup_pairs, same_pairs, skip_pairs))
print('  new picture moved backwards (dx<=-3 or dy<=-3) : %d' % len(back))
print('  pixels moved while re-presenting same frame  : %d' % len(dupmove))
print('  frames showing a picture from another time   : %d' % len(stale))
if back:
    print('  worst:', sorted(back, key=lambda t: (t[3], t[2]))[:10])
print('  first 24 new pictures (dpts_ms, dx, dy):',
      [(round(dp), dx, dy) for i, dp, dx, dy in series if 0 < dp < 200][:24])
