import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\input_server.py')
s = p.read_text(encoding='utf-8')

s = s.replace("""import argparse
import ctypes
import socket""", """import argparse
import ctypes
import ctypes.wintypes
import socket""", 1)

s = s.replace("""user32 = ctypes.windll.user32""", """# must happen before any window/user32 call, otherwise coordinates are virtualised
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

user32 = ctypes.windll.user32""", 1)

p.write_text(s, encoding='utf-8')
print('ok', len(s))
