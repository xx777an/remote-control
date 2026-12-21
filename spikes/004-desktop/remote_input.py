"""Real Windows input injection for the authorized remote-control session.

The viewer sends pointer positions in frame pixels; each event is mapped onto the
primary screen proportionally and injected with ``SendInput``. Nothing here restricts
the target window: the machine owner authorized full control of this desktop, so the
only guard rails are the session lifetime and the armed flag.
"""
import ctypes
import ctypes.wintypes as wintypes

from real_input import (INPUT, INPUT_KEYBOARD, INPUT_MOUSE, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE,
                        KEYBDINPUT, MOUSEINPUT, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN,
                        MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MOVE, SM_CXSCREEN, SM_CYSCREEN, _key,
                        _send, user32)

MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_EXTENDEDKEY = 0x0001
WHEEL_DELTA = 120
BUTTONS = {1: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
           2: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
           3: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)}
EXTENDED_KEYS = frozenset((0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B,
                           0x5C, 0x5D, 0x90, 0x91))


def map_point(frame, point, screen):
    """Map a point in frame pixels onto primary-screen pixels; pure and clamped."""
    frame_w, frame_h = frame
    screen_w, screen_h = screen
    if min(frame_w, frame_h, screen_w, screen_h) <= 0:
        raise ValueError('bad size')
    x = min(max(0, point[0]), frame_w - 1)
    y = min(max(0, point[1]), frame_h - 1)
    return (min(screen_w - 1, x * screen_w // frame_w),
            min(screen_h - 1, y * screen_h // frame_h))


SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
SPI_GETDRAGFULLWINDOWS = 0x0025
SPI_SETDRAGFULLWINDOWS = 0x0026


def drag_full_windows():
    """True when a window shows its contents while being dragged (not just an outline)."""
    value = wintypes.BOOL()
    return bool(value.value) if user32.SystemParametersInfoW(SPI_GETDRAGFULLWINDOWS, 0,
                                                            ctypes.byref(value), 0) else None


def set_drag_full_windows(enabled):
    """Toggle 'show window contents while dragging'.

    The value goes in uiParam for this one (pvParam must be NULL) -- passing a
    pointer makes the call return success while changing nothing.
    """
    return bool(user32.SystemParametersInfoW(SPI_SETDRAGFULLWINDOWS, 1 if enabled else 0,
                                             None, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE))


def acceleration():
    """Current pointer-acceleration triple (threshold1, threshold2, accel), or None."""
    buf = (ctypes.c_int * 3)()
    return tuple(buf) if user32.SystemParametersInfoW(SPI_GETMOUSE, 0, buf, 0) else None


def set_acceleration(accel):
    """Turn pointer acceleration on (the saved triple) or off ((0, 0, 0)).

    Measured here: with the default (6, 10, 1) an injected dx=60 lands as 143 pixels
    and the ratio changes with flick speed, so aim drifts; with (0, 0, 0) the same 60
    lands exactly as 60. Relative mouse games need that 1:1 mapping.
    """
    tri = (ctypes.c_int * 3)(*(accel or (0, 0, 0)))
    return bool(user32.SystemParametersInfoW(SPI_SETMOUSE, 0, tri, 0))


class RemoteInput:
    """Turns session messages into real SendInput events while armed."""

    def __init__(self, frame, screen=None):
        self.frame = frame
        self.screen = screen or (user32.GetSystemMetrics(SM_CXSCREEN),
                                 user32.GetSystemMetrics(SM_CYSCREEN))
        self.armed = False
        self.counts = {'mouse_move': 0, 'button': 0, 'wheel': 0, 'key': 0}
        self.last_point = None
        self.typeahead = []

    # ---- OS-facing primitives, replaced by recording doubles in tests
    def _move(self, screen_x, screen_y):
        user32.SetCursorPos(screen_x, screen_y)
        move = INPUT(type=INPUT_MOUSE)
        move.union.mi = MOUSEINPUT(dx=screen_x * 65535 // max(1, self.screen[0] - 1),
                                   dy=screen_y * 65535 // max(1, self.screen[1] - 1),
                                   mouseData=0, dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                                   time=0, dwExtraInfo=None)
        _send([move])

    def _rel(self, dx, dy):
        """Relative move: the only form that reaches games reading raw input.

        Absolute moves (SetCursorPos / MOUSEEVENTF_ABSOLUTE) produce no WM_INPUT, so a
        game never sees them. Verified with tools/raw_probe.py: relative SendInput is
        delivered verbatim and is still delivered while the cursor is clamped at an edge.
        """
        dx = max(-10000, min(10000, int(dx)))
        dy = max(-10000, min(10000, int(dy)))
        if not (dx or dy):
            return
        item = INPUT(type=INPUT_MOUSE)
        item.union.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE,
                                   time=0, dwExtraInfo=None)
        _send([item])

    def _button(self, number, down):
        flag = BUTTONS[number][0 if down else 1]
        item = INPUT(type=INPUT_MOUSE)
        item.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=None)
        _send([item])

    def _wheel(self, delta):
        item = INPUT(type=INPUT_MOUSE)
        item.union.mi = MOUSEINPUT(dx=0, dy=0, mouseData=delta & 0xFFFFFFFF,
                                   dwFlags=MOUSEEVENTF_WHEEL, time=0, dwExtraInfo=None)
        _send([item])

    def _key(self, vk, scan, char, down):
        if char:
            items = [_key(char, KEYEVENTF_UNICODE), _key(char, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
            _send(items)
            return
        item = INPUT(type=INPUT_KEYBOARD)
        flags = (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0) | (0 if down else KEYEVENTF_KEYUP)
        item.union.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
        _send([item])

    # ---- session side
    def arm(self):
        self.armed = True

    def disarm(self):
        self.armed = False

    def handle(self, message):
        """Apply one decoded viewer message; returns the event kind that was injected."""
        if not self.armed:
            raise PermissionError('session is not armed')
        kind = message['type']
        if kind == 'mouse_move':
            x, y = map_point(self.frame, (message['x'], message['y']), self.screen)
            self._move(x, y)
            self.last_point = (x, y)
        elif kind == 'button':
            self._button(message['button'], message['down'])
        elif kind == 'wheel':
            self._wheel(message['delta'])
        elif kind == 'key':
            self._key(message['vk'], message['scan'], message['char'], message['down'])
            if message['char'] and message['down']:
                self.typeahead.append(chr(message['char']))
        else:
            raise ValueError(f'not an input message: {kind}')
        self.counts[kind] += 1
        return kind
