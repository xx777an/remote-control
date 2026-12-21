import ctypes
import subprocess
import time
from ctypes import wintypes

u = ctypes.windll.user32
exe = r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\bin\mfdec.exe'
log = open(r'C:\Users\Administrator\AppData\Local\hermes\cache\scratch\resize-test.log', 'w')
p = subprocess.Popen([exe, '--url', 'http://127.0.0.1:8860/live', '--x', '60', '--y', '60',
                      '--w', '640', '--h', '360', '--seconds', '12', '--tearing'],
                     stdout=log, stderr=subprocess.STDOUT)
time.sleep(3)

found = []


def cb(hwnd, lparam):
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == p.pid:
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            found.append((hwnd, buf.value))
    return True


WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
u.EnumWindows(WNDENUMPROC(cb), None)
print('windows', found)
if found:
    hwnd = found[0][0]
    u.ShowWindow(ctypes.c_void_p(hwnd), 3)
    time.sleep(2)
    r = wintypes.RECT()
    u.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    print('client area after maximize', r.right, r.bottom)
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
