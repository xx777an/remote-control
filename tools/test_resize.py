import ctypes
import subprocess
import time

u = ctypes.windll.user32
k = ctypes.windll.kernel32
u.FindWindowW.restype = ctypes.c_void_p
u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]

exe = r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\bin\mfdec.exe'
log = open(r'C:\Users\Administrator\AppData\Local\hermes\cache\scratch\resize-test.log', 'w')
p = subprocess.Popen([exe, '--url', 'http://127.0.0.1:8860/live', '--x', '60', '--y', '60',
                      '--w', '640', '--h', '360', '--seconds', '12', '--tearing'],
                     stdout=log, stderr=subprocess.STDOUT)
time.sleep(3)
hwnd = u.FindWindowW('vpldec S4.2', None)
print('hwnd', hwnd)
u.ShowWindow(ctypes.c_void_p(hwnd), 3)   # SW_MAXIMIZE
time.sleep(2)
rect = ctypes.wintypes.RECT() if hasattr(ctypes, 'wintypes') else None
from ctypes import wintypes
r = wintypes.RECT()
u.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
print('client area after maximize', r.right, r.bottom)
# click near the centre of the client area
pt = wintypes.POINT(r.right // 2, r.bottom // 2)
u.ClientToScreen(ctypes.c_void_p(hwnd), ctypes.byref(pt))
u.SetCursorPos(pt.x, pt.y)
time.sleep(0.3)
u.mouse_event(0x0002, 0, 0, 0, 0)
u.mouse_event(0x0004, 0, 0, 0, 0)
time.sleep(0.5)
p.wait()
log.close()
print('done')
