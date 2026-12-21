"""Real Windows input injection with a foreground-window guard; single shot per authorization."""
import ctypes
import ctypes.wintypes as wintypes

user32 = ctypes.WinDLL('user32', use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
SM_CXSCREEN, SM_CYSCREEN = 0, 1


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('mouseData', wintypes.DWORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD),
                ('dwExtraInfo', ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('union', _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)


kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user32.BringWindowToTop.argtypes = (wintypes.HWND,)


def claim_foreground(handle):
    """Bring an owned window to the foreground without synthesising keystrokes."""
    current = user32.GetForegroundWindow()
    if current == handle:
        return True
    owner_thread = user32.GetWindowThreadProcessId(current, None)
    mine = kernel32.GetCurrentThreadId()
    attached = bool(user32.AttachThreadInput(mine, owner_thread, True))
    try:
        user32.ShowWindow(handle, 9)
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
    finally:
        if attached:
            user32.AttachThreadInput(mine, owner_thread, False)
    return user32.GetForegroundWindow() == handle


def _send(items):
    array = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), array, ctypes.sizeof(INPUT)) != len(items):
        raise OSError(ctypes.get_last_error(), 'SendInput failed')


def _key(scan, flags):
    item = INPUT(type=INPUT_KEYBOARD)
    item.union.ki = KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
    return item


class GuardedInput:
    """One click and one fixed text string, only into a window whose title matches."""

    SAMPLE = '远控输入测试'

    def __init__(self, title, *, click_point=(40, 40)):
        self.title = title
        self.click_point = click_point
        self.used = False
        self.trace = []

    def foreground_title(self):
        handle = user32.GetForegroundWindow()
        buffer = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(handle, buffer, 256)
        return handle, buffer.value

    def check_window(self):
        handle, title = self.foreground_title()
        if self.title not in title:
            raise PermissionError(f'foreground window is not the fixture ({title!r})')
        rect = wintypes.RECT()
        user32.GetClientRect(handle, ctypes.byref(rect))
        x, y = self.click_point
        if not (0 <= x < rect.right and 0 <= y < rect.bottom):
            raise PermissionError('click point outside the fixture window')
        return handle, rect

    def click(self):
        if self.used:
            raise PermissionError('input authorization already used')
        handle, _ = self.check_window()
        screen_x, screen_y = self.click_point
        point = wintypes.POINT(screen_x, screen_y)
        user32.ClientToScreen(handle, ctypes.byref(point))
        screen_w = user32.GetSystemMetrics(SM_CXSCREEN)
        screen_h = user32.GetSystemMetrics(SM_CYSCREEN)
        if not (0 <= point.x < screen_w and 0 <= point.y < screen_h):
            raise PermissionError('target point off screen')
        user32.SetCursorPos(point.x, point.y)
        move = INPUT(type=INPUT_MOUSE)
        move.union.mi = MOUSEINPUT(dx=point.x * 65535 // max(1, screen_w - 1),
                                   dy=point.y * 65535 // max(1, screen_h - 1), mouseData=0,
                                   dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, time=0,
                                   dwExtraInfo=None)
        down = INPUT(type=INPUT_MOUSE)
        down.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTDOWN,
                                   time=0, dwExtraInfo=None)
        up = INPUT(type=INPUT_MOUSE)
        up.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP,
                                 time=0, dwExtraInfo=None)
        _send([move, down, up])
        self.trace.append(('click', point.x, point.y))
        return point.x, point.y

    def type_sample(self):
        if self.used:
            raise PermissionError('input authorization already used')
        self.check_window()
        encoded = self.SAMPLE.encode('utf-16-le')
        scans = [int.from_bytes(encoded[i:i + 2], 'little') for i in range(0, len(encoded), 2)]
        items = []
        for scan in scans:
            items.append(_key(scan, KEYEVENTF_UNICODE))
            items.append(_key(scan, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        _send(items)
        self.trace.append(('text', self.SAMPLE))
        return self.SAMPLE

    def finish(self):
        self.used = True
        return list(self.trace)
