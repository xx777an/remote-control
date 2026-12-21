"""Pan a detailed image inside a popup window, so the capture pipeline sees dense motion.

Usage: pan_image.py --img tools/quality_chart.png --pos 1920,430 --size 1700,520 --seconds 60 [--speed 900]
"""
import argparse, time, ctypes as c, tkinter as tk
from PIL import Image, ImageTk

ap = argparse.ArgumentParser()
ap.add_argument('--img', required=True)
ap.add_argument('--pos', default='1920,430')
ap.add_argument('--size', default='1700,520')
ap.add_argument('--seconds', type=float, default=60)
ap.add_argument('--speed', type=float, default=900, help='px per second')
a = ap.parse_args()
x, y = (int(v) for v in a.pos.split(','))
w, h = (int(v) for v in a.size.split(','))

root = tk.Tk()
root.overrideredirect(True)
root.geometry('%dx%d+%d+%d' % (w, h, x, y))
c.windll.winmm.timeBeginPeriod(1)
src = Image.open(a.img).convert('RGB')
if src.width < 2 * w or src.height < 2 * h:
    src = src.resize((max(src.width, 2 * w), max(src.height, 2 * h)), Image.LANCZOS)
big = ImageTk.PhotoImage(src)
cv = tk.Canvas(root, width=w, height=h, highlightthickness=0, bd=0)
cv.pack()
item = cv.create_image(0, 0, anchor='nw', image=big)
root.update_idletasks()
root.update()
hwnd = c.windll.user32.GetAncestor(root.winfo_id(), 2)
c.windll.user32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0040)
root.lift()

t0 = time.perf_counter()
dx_max = -(src.width - w)
dy_max = -(src.height - h)


def tick():
    t = time.perf_counter() - t0
    if t >= a.seconds:
        root.destroy()
        return
    px = int(t * a.speed)
    py = int(t * a.speed * 0.37)
    ox = -((px % max(1, -dx_max)) if dx_max else 0)
    oy = -((py % max(1, -dy_max)) if dy_max else 0)
    cv.coords(item, ox, oy)
    root.after(6, tick)


tick()
root.mainloop()
