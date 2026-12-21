"""Flash a window between black and white at a fixed cadence.

Latency measurement without clocks: record the whole desktop, then compare the moment
the flash window changes on the host with the moment the same change appears inside the
remote window. The lag in frames / 60 is the true end-to-end latency.
"""
import sys
import tkinter as tk

PERIOD_MS = int(sys.argv[1]) if len(sys.argv) > 1 else 800
root = tk.Tk()
root.title("flash")
root.geometry("500x400+300+250")
root.attributes("-topmost", True)
state = {"white": False}


def toggle():
    state["white"] = not state["white"]
    root.configure(bg="white" if state["white"] else "black")
    root.after(PERIOD_MS, toggle)


root.after(PERIOD_MS, toggle)
root.mainloop()
