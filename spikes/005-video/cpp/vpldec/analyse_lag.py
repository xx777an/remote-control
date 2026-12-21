"""For every presented frame, find which *other* presented frame it actually shows.

Zero-shift SAD against a window of neighbouring frames. A healthy pipeline gives
best_match = i-1 for a new picture and i-1..i-3 for a repeated present; anything
else means the client put a picture from a different point in time on screen.
"""
import sys, glob, os
import numpy as np
from PIL import Image

d = sys.argv[1]
W = int(sys.argv[2]) if len(sys.argv) > 2 else 14       # search window (frames each side)
R0, R1, C0, C1 = 200, 400, 120, 760

files = sorted(glob.glob(os.path.join(d, '*.bmp')))
def load(p):
    a = np.asarray(Image.open(p).convert('L'), dtype=np.int16)[R0:R1, C0:C1]
    return a[::2, ::2]

frames = [load(p) for p in files]
n = len(frames)
best = []
for i in range(n):
    cands = []
    for j in range(max(0, i - W), min(n, i + W + 1)):
        if j == i:
            continue
        cands.append((float(np.abs(frames[i] - frames[j]).mean()), j))
    cands.sort()
    err, j = cands[0]
    second = cands[1][0]
    best.append((i, j, err, second - err))

lag = [i - j for i, j, e, m in best]
print('frames', n)
print('lag (i - best_match): p50 %d  %s' % (int(np.median(lag)),
      {k: lag.count(k) for k in sorted(set(lag))}))
# a stale frame is one whose best match is not a neighbouring duplicate: |lag| > 2
bad = [(i, j, round(e, 2), round(m, 2)) for i, j, e, m in best if abs(i - j) > 2]
print('stale/out-of-order presents (|lag|>2):', len(bad))
for b in bad[:25]:
    print('   frame %3d matches frame %3d  sad=%.2f margin=%.2f' % b)
print('first 40 lags:', lag[:40])
