"""Only generates local synthetic visual and audio markers; captures nothing."""
import array
import ctypes
import math
import time
import tkinter as tk
import wave
import winsound
from tempfile import TemporaryDirectory
from pathlib import Path

ctypes.windll.user32.SetProcessDPIAware()
with TemporaryDirectory(prefix='rtc-av-marker-') as d:
    wav=Path(d)/'pulse.wav'
    with wave.open(str(wav),'wb') as w:
        w.setparams((2,2,48000,0,'NONE','not compressed'))
        frames, ramp = 7680, 240  # 160 ms pulse; taper the first and last 5 ms.
        w.writeframes(array.array('h',(
            int(3100 * math.sin(2*math.pi*613*n/48000)
                * min(1, n/ramp, (frames-1-n)/ramp))
            for n in range(frames) for _ in range(2)
        )).tobytes())
    win=tk.Tk()
    win.overrideredirect(True)
    win.attributes('-topmost',True)
    win.geometry(f'440x300+{win.winfo_screenwidth()//2-220}+{win.winfo_screenheight()//2-150}')
    win.configure(bg='#101010')
    win.update()
    for delay in (954,1231,1427,1085,1749,1034,1370,1678,1099,1510,1177,1343):
        win.configure(bg='#ff00ff'); win.update_idletasks()
        winsound.PlaySound(str(wav),winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        end=time.monotonic()+.40
        while time.monotonic()<end:
            win.update(); time.sleep(.005)
        win.configure(bg='#101010')
        end=time.monotonic()+delay/1000
        while time.monotonic()<end:
            win.update(); time.sleep(.006)
    winsound.PlaySound(None,0)
    win.destroy()
