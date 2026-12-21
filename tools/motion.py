"""A dependable motion source for latency tests: a Tk window that repaints at 60 Hz.

The earlier pan_image tool sometimes failed to move, which made every measurement
ambiguous. This one is a plain Tkinter canvas: a bar sweeps left to right and the
millisecond clock is redrawn every tick, so any client that receives the stream must
show motion and a timestamp.
"""
import sys
import tkinter as tk
from datetime import datetime

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 120.0
W, H = 720, 240
root = tk.Tk()
root.title("motion")
root.geometry("%dx%d+200+180" % (W, H))
root.attributes("-topmost", True)
cv = tk.Canvas(root, width=W, height=H, bg="black", highlightthickness=0)
cv.pack(fill="both", expand=True)
bar = cv.create_rectangle(0, 40, 90, 120, fill="#e0e0e0", outline="")
label = cv.create_text(W // 2, 180, text="", fill="#00ff88", font=("Consolas", 34, "bold"))
x = 0
frames = 0


def tick():
    global x, frames
    x = (x + 9) % (W + 90)
    cv.coords(bar, x, 40, x + 90, 120)
    cv.itemconfig(label, text=datetime.now().strftime("%H:%M:%S.%f")[:-3])
    frames += 1
    if frames > SECONDS * 60:
        root.destroy()
        return
    root.after(16, tick)


root.after(16, tick)
root.mainloop()
