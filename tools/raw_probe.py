"""Measure whether injected mouse movement reaches the raw-input (WM_INPUT) path.

Games read raw input, not cursor coordinates. This probe registers a raw-input sink
on a message-only window and counts the deltas that arrive while it injects:
  1. relative SendInput in the middle of the screen
  2. relative SendInput while the cursor is clamped at the right edge
  3. absolute SendInput (what the current desktop mode sends)
  4. SetCursorPos alone (what the current 'm' handler does)
"""
import ctypes, ctypes.wintypes as wt, sys, time, threading

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
WM_INPUT = 0x00FF
HWND_MESSAGE = wt.HWND(-3)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wt.LONG), ('dy', wt.LONG), ('mouseData', wt.DWORD), ('dwFlags', wt.DWORD),
                ('time', wt.DWORD), ('dwExtraInfo', ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wt.WORD), ('wScan', wt.WORD), ('dwFlags', wt.DWORD), ('time', wt.DWORD),
                ('dwExtraInfo', ctypes.POINTER(ctypes.c_ulong))]


class _U(ctypes.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', wt.DWORD), ('union', _U)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [('usUsagePage', wt.USHORT), ('usUsage', wt.USHORT), ('dwFlags', wt.DWORD),
                ('hwndTarget', wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [('dwType', wt.DWORD), ('dwSize', wt.DWORD), ('hDevice', wt.HANDLE),
                ('wParam', wt.WPARAM)]


class _Buttons(ctypes.Union):
    _fields_ = [('ulButtons', wt.ULONG),
                ('parts', ctypes.c_ushort * 2)]   # usButtonFlags, usButtonData


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ('buttons',)
    _fields_ = [('usFlags', wt.USHORT), ('buttons', _Buttons), ('ulRawButtons', wt.ULONG),
                ('lLastX', wt.LONG), ('lLastY', wt.LONG), ('ulExtraInformation', wt.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [('header', RAWINPUTHEADER), ('mouse', RAWMOUSE)]


user32.SendInput.argtypes = (wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wt.UINT
user32.GetCursorPos.argtypes = (ctypes.POINTER(wt.POINT),)
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
user32.GetRawInputData.argtypes = (wt.HANDLE, wt.UINT, ctypes.c_void_p,
                                   ctypes.POINTER(wt.UINT), wt.UINT)
user32.GetRawInputData.restype = wt.UINT
user32.RegisterRawInputDevices.argtypes = (ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT)
user32.DefWindowProcW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

samples = []          # (time, lLastX, lLastY)
_recv = []


def pump(seconds):
    end = time.perf_counter() + seconds
    msg = wt.MSG()
    while time.perf_counter() < end:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            if msg.message == WM_INPUT:
                size = wt.UINT(ctypes.sizeof(RAWINPUT))
                buf = RAWINPUT()
                got = user32.GetRawInputData(msg.lParam, RID_INPUT, ctypes.byref(buf),
                                             ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER))
                if got not in (0, 0xFFFFFFFF) and buf.header.dwType == RIM_TYPEMOUSE:
                    m = buf.mouse
                    if not (m.usFlags & 0x01):      # not MOUSE_MOVE_ABSOLUTE
                        _recv.append((time.perf_counter(), m.lLastX, m.lLastY))
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.002)


def rel(dx, dy, n=1):
    items = []
    for _ in range(n):
        it = INPUT(type=INPUT_MOUSE)
        it.union.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE,
                                 time=0, dwExtraInfo=None)
        items.append(it)
    arr = (INPUT * len(items))(*items)
    return user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))


def abso(x, y, sw, sh):
    it = INPUT(type=INPUT_MOUSE)
    it.union.mi = MOUSEINPUT(dx=x * 65535 // max(1, sw - 1), dy=y * 65535 // max(1, sh - 1),
                             mouseData=0, dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                             time=0, dwExtraInfo=None)
    return user32.SendInput(1, ctypes.byref(it), ctypes.sizeof(INPUT))


def cursor():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def main():
    argv = sys.argv[1:]
    # --listen N: only count WM_INPUT for N seconds, injecting nothing. Lets another process
    # (the client, or a script driving input_server) be the injector, so what is measured is
    # exactly what a game would receive.
    listen = 0.0
    if '--listen' in argv:
        listen = float(argv[argv.index('--listen') + 1])
    hinst = kernel32.GetModuleHandleW(None)
    user32.CreateWindowExW.restype = wt.HWND
    user32.CreateWindowExW.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
                                       wt.HMENU, wt.HINSTANCE, wt.LPVOID)
    hwnd = user32.CreateWindowExW(0, 'STATIC', 'raw-probe', 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
    assert hwnd, ctypes.get_last_error()
    rid = RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd)
    assert user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)), ctypes.get_last_error()
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    print(f'screen {sw}x{sh} hwnd={hwnd}')

    if listen > 0:
        # pure counter: no injection at all, so every WM_INPUT comes from outside
        t0 = time.perf_counter()
        last_n, last_t = 0, 0.0
        while time.perf_counter() - t0 < listen:
            pump(0.5)
            n = len(_recv)
            sx = sum(d[1] for d in _recv)
            sy = sum(d[2] for d in _recv)
            el = time.perf_counter() - t0
            print(f'{el:5.1f}s raw_events={n:<5} (+{n - last_n:<4}) raw_sum=({sx},{sy}) '
                  f'rate={n / max(0.001, el):6.1f}/s', flush=True)
            last_n = n
        print(f'TOTAL raw_events={len(_recv)} raw_sum=({sum(d[1] for d in _recv)},'
              f'{sum(d[2] for d in _recv)}) over {listen:.1f}s', flush=True)
        return

    def script():
        time.sleep(0.4)

        def phase(name, fn, seconds=1.2):
            _recv.clear()
            before = cursor()
            fn()
            time.sleep(seconds)
            after = cursor()
            sums = [sum(d[1] for d in _recv), sum(d[2] for d in _recv)]
            print(f'{name:<34} raw_events={len(_recv):<4} raw_sum={sums} '
                  f'cursor {before}->{after}')

        user32.SetCursorPos(sw // 2, sh // 2)
        time.sleep(0.3)
        phase('relative x50 dx=+5 dy=+3', lambda: rel(5, 3, 50))
        phase('relative x50 dx=0 dy=0 (noise)', lambda: rel(0, 0, 50), 0.6)
        user32.SetCursorPos(sw - 1, sh // 2)
        time.sleep(0.3)
        phase('relative at right edge x30 dx=+5', lambda: rel(5, 0, 30))
        user32.SetCursorPos(sw // 2, sh // 2)
        time.sleep(0.3)
        phase('absolute to 100,100 x10', lambda: [abso(100, 100, sw, sh) for _ in range(10)])
        phase('SetCursorPos 300,300 x10', lambda: [user32.SetCursorPos(300 + i, 300) for i in range(10)])
        phase('relative dx=-2000 (big)', lambda: rel(-2000, 0, 1))

    threading.Thread(target=script, daemon=True).start()
    pump(9)


if __name__ == '__main__':
    main()
