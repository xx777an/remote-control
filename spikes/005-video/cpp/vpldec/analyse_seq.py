"""Measure the horizontal motion of the sliding test card between consecutive captured
frames. The card is the bright text window; its content slides at a constant speed, so a
correct pipeline yields a constant positive (leftward) column-profile shift. Any negative
shift means the client put an older picture on screen than the one before it.

Usage: python analyse_seq.py DIR [--rows 205:395] [--cols 120:760]
"""
import sys, glob, os
import numpy as np
from PIL import Image

d = sys.argv[1]
# client window region that holds the panned card: host (200..1100, 300..600) scaled by 720/1080
r0, r1 = 200, 400
c0, c1 = 120, 760

files = sorted(glob.glob(os.path.join(d, '*.bmp')))
if not files:
    raise SystemExit('no bmp in ' + d)

def profile(p):
    im = Image.open(p).convert('L')
    a = np.asarray(im, dtype=np.float32)[r0:r1, c0:c1]
    # vertical edges only: invariant to vertical drift of the panned image
    g = np.abs(np.diff(a, axis=1))
    return g.mean(axis=0)

def shift(p, q, rng=160):
    """integer dx maximising normalised correlation between p and q shifted by dx"""
    best, bd = -2.0, 0
    n = len(p)
    for dx in range(-rng, rng + 1):
        if dx >= 0:
            a, b = p[dx:], q[:n - dx]
        else:
            a, b = p[:n + dx], q[-dx:]
        if len(a) < 100:
            continue
        a = a - a.mean(); b = b - b.mean()
        na = np.linalg.norm(a); nb = np.linalg.norm(b)
        if na < 1e-6 or nb < 1e-6:
            continue
        r = float(np.dot(a, b) / (na * nb))
        if r > best:
            best, bd = r, dx
    return bd, best

prev = profile(files[0])
series = []
for i in range(1, len(files)):
    cur = profile(files[i])
    dx, r = shift(prev, cur)
    series.append((i, dx, r))
    prev = cur

dxs = [s[1] for s in series]
rs = [s[2] for s in series]
print('frames', len(files), 'pairs', len(series))
print('shift px: p50 %.1f  mean %.2f  min %d  max %d' % (np.median(dxs), np.mean(dxs), min(dxs), max(dxs)))
conf = np.array(rs)
print('correlation: p05 %.2f p50 %.2f' % (np.percentile(conf, 5), np.median(conf)))
back = [(i, dx) for i, dx, r in series if dx <= -3 and r > 0.3]
zero = [(i, dx) for i, dx, r in series if abs(dx) <= 1 and r > 0.3]
print('backward steps (dx<=-3, r>0.3):', len(back))
print('stalled steps (|dx|<=1, r>0.3):', len(zero))
print('first 40 shifts:', dxs[:40])
if back:
    print('backward at frames:', back[:40])
