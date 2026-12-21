"""Generate the 1920x1080 quality chart used to compare encoders objectively.

Sections are chosen so that PSNR/SSIM differences track what a human sees:
small CJK text, 1 px hairlines, a smooth gradient (banding), a saturated
checkerboard (chroma), and a moving-free static area so any difference is
purely codec, not motion.
"""
import sys, pathlib
from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FONT = r"C:\Windows\Fonts\msyh.ttc"


def font(sz):
    try:
        return ImageFont.truetype(FONT, sz)
    except OSError:
        return ImageFont.load_default()


def build(out=pathlib.Path(__file__).with_name('quality_chart.png')):
    im = Image.new('RGB', (W, H), (18, 18, 20))
    d = ImageDraw.Draw(im)
    half = W // 2
    # left top: small CJK text block (text sharpness)
    d.rectangle([0, 0, half, H // 2], fill=(248, 248, 248))
    y = 20
    for sz in (12, 14, 16, 20, 28, 40):
        d.text((24, y), f"{sz}px 远程桌面清晰度测试 ABCDEFG abcdefg 0123456789 徐安澜", font=font(sz), fill=(10, 10, 10))
        y += sz + 14
    # left bottom: 1 px hairlines and fine grid
    for i in range(0, half, 4):
        d.line([(i, H // 2), (i, H)], fill=(0, 0, 0) if (i // 4) % 2 else (255, 255, 255), width=1)
    for j in range(H // 2, H, 6):
        d.line([(0, j), (half, j)], fill=(90, 90, 90), width=1)
    # right top: smooth gradient (banding)
    for x in range(half, W):
        t = (x - half) / (W - half)
        d.line([(x, 0), (x, H // 2)], fill=(int(255 * t), int(120 + 100 * t), int(255 * (1 - t))), width=1)
    # right bottom: saturated checkerboard (chroma)
    cell = 16
    for yy in range(H // 2, H, cell):
        for xx in range(half, W, cell):
            on = ((xx // cell) + (yy // cell)) % 2
            d.rectangle([xx, yy, xx + cell - 1, yy + cell - 1],
                        fill=(220, 30, 40) if on else (20, 90, 220))
    im.save(out)
    return out


def show(out, x=0, y=0, w=W, h=H):
    """Borderless always-on-top window showing the chart at an exact rect."""
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI: 1 window px == 1 screen px
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
    import tkinter as tk
    from PIL import ImageTk
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    root.geometry(f"{w}x{h}+{x}+{y}")
    img = ImageTk.PhotoImage(Image.open(out))
    lbl = tk.Label(root, image=img, borderwidth=0, highlightthickness=0)
    lbl.pack()
    root.update()
    try:  # a browser in fullscreen also claims topmost; force ours to the front
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        ctypes.windll.user32.SetWindowPos(hwnd, -1, x, y, w, h, 0x0040)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    root.after(int(sys.argv[2]) * 1000 if len(sys.argv) > 2 else 120000, root.destroy)
    root.mainloop()


if __name__ == '__main__':
    p = build()
    print(p, flush=True)
    if '--show' in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith('--')]
        x = int(args[0]) if args else 0
        y = int(args[1]) if len(args) > 1 else 0
        show(p, x, y)
