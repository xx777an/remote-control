"""Objective quality metrics: PSNR, SSIM (numpy, 11 px gaussian), and sharpness.

Used to compare our encoder against another product on identical source content
at identical bitrate, so "clearer/blurrier" stops being a matter of opinion.
"""
import numpy as np
from PIL import Image


def load(path, size=None):
    im = Image.open(path).convert('RGB')
    if size and im.size != size:
        im = im.resize(size, Image.LANCZOS)
    return np.asarray(im, dtype=np.float64)


def psnr(a, b):
    mse = float(np.mean((a - b) ** 2))
    return 99.0 if mse <= 1e-12 else 10 * np.log10((255.0 ** 2) / mse)


def _box_mean(img, k=8):
    """Mean over a k×k window via an integral image (fast, exact)."""
    pad = k // 2
    p = np.pad(img, ((pad, pad + 1), (pad, pad + 1)), mode='reflect')
    ii = p.cumsum(0).cumsum(1)
    ii = np.pad(ii, ((1, 0), (1, 0)))
    h, w = img.shape
    s = ii[k:k + h, k:k + w] - ii[:h, k:k + w] - ii[k:k + h, :w] + ii[:h, :w]
    return s / (k * k)


def ssim(a, b, k=8):
    """Mean SSIM per channel, uniform k×k window (skimage-compatible form)."""
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    vals = []
    for c in range(3):
        x, y = a[:, :, c], b[:, :, c]
        mx, my = _box_mean(x, k), _box_mean(y, k)
        sxx = _box_mean(x * x, k) - mx * mx
        syy = _box_mean(y * y, k) - my * my
        sxy = _box_mean(x * y, k) - mx * my
        s = ((2 * mx * my + C1) * (2 * sxy + C2)) / ((mx ** 2 + my ** 2 + C1) * (sxx + syy + C2))
        vals.append(float(np.mean(s)))
    return float(np.mean(vals))


def sharpness(a):
    """Variance of a 4-neighbour laplacian on luma: drops when detail is smeared."""
    y = 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    lap = (-4 * y[1:-1, 1:-1] + y[:-2, 1:-1] + y[2:, 1:-1] + y[1:-1, :-2] + y[1:-1, 2:])
    return float(lap.var())


def refine(ref, img, y0=0, x0=0, r=6):
    """Pick the best crop origin of `img` inside `ref` within ±r of (y0, x0).

    Geometry is known up front (we place the chart and know the client window),
    so only a local search is needed; a global search on JPEG-decoded frames is
    unreliable when the frame has a black border.
    """
    def luma(a):
        return 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    ry, iy = luma(ref), luma(img)
    h, w = iy.shape
    best, best_c = (y0, x0), None
    for y in range(max(0, y0 - r), y0 + r + 1):
        for x in range(max(0, x0 - r), x0 + r + 1):
            patch = ry[y:y + h, x:x + w]
            if patch.shape != iy.shape:
                continue
            c = float(np.mean((patch - iy) ** 2))
            if best_c is None or c < best_c:
                best_c, best = c, (y, x)
    return best


def crop_shift(ref, dy, dx):
    """Crop `ref` starting at absolute (dy, dx) — matches align()'s output."""
    return ref[dy:, dx:]


if __name__ == '__main__':
    import sys
    ref, img = load(sys.argv[1]), load(sys.argv[2])
    dy, dx = align(ref, img) if len(sys.argv) < 4 else (0, 0)
    r = crop_shift(ref, dy, dx)
    n = min(r.shape[0], img.shape[0]), min(r.shape[1], img.shape[1])
    r, i = r[:n[0], :n[1]], img[:n[0], :n[1]]
    print(f"offset dy={dy} dx={dx} size={n[1]}x{n[0]}")
    print(f"PSNR {psnr(r, i):.2f} dB   SSIM {ssim(r, i):.5f}   sharp ref {sharpness(r):.1f} / img {sharpness(i):.1f}")
