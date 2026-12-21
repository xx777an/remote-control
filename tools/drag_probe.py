"""Ask the pixels: does a window paint its contents while being dragged?

DragFullWindows reads 0 through SPI_GETDRAGFULLWINDOWS on this host and
SPI_SETDRAGFULLWINDOWS reports success while changing nothing, so measure the behavior:
a red window is dragged 250 px and the pixel inside its new position is sampled while the
button is still held.

red  -> the window body moved with the title bar (full drag)
other-> only an outline moved; nothing painted until the drop
"""
import ctypes, ctypes.wintypes as wt, subprocess, sys, time
from pathlib import Path
from PIL import ImageGrab

user32 = ctypes.WinDLL('user32')
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.mouse_event.argtypes = (wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p)
LEFTDOWN, LEFTUP = 0x0002, 0x0004

X, Y, W, H = 300, 300, 420, 300


def px(x, y):
    return ImageGrab.grab(bbox=(x, y, x + 1, y + 1)).getpixel((0, 0))[:3]


def main():
    here = Path(__file__).resolve().parent
    win = subprocess.Popen([sys.executable, str(here / 'drag_window.py')])
    try:
        time.sleep(3.0)
        before = px(X + W // 2, Y + H * 2 // 3)
        print('inside window before drag:', before)
        if before[0] < 180 or before[1] > 90:
            print('ABORT: target window not visible, no drag injected')
            return 2
        user32.SetCursorPos(X + W // 2, Y + 12)
        time.sleep(0.2)
        user32.mouse_event(LEFTDOWN, 0, 0, 0, None)
        for i in range(1, 11):
            user32.SetCursorPos(X + W // 2 + 25 * i, Y + 12)
            time.sleep(0.03)
        time.sleep(0.4)
        moved = px(X + W // 2 + 250, Y + H * 2 // 3)
        origin = px(X + W // 2, Y + H * 2 // 3)
        user32.mouse_event(LEFTUP, 0, 0, 0, None)
        time.sleep(0.4)
        after = px(X + W // 2 + 250, Y + H * 2 // 3)
        print('mid-drag at new spot:', moved, '| old spot:', origin, '| after drop:', after)
        full = moved[0] > 180 and moved[1] < 90
        print('VERDICT:', 'FULL (contents painted while dragging)' if full
              else 'OUTLINE ONLY (window body not painted while dragging)')
        return 0 if full else 1
    finally:
        user32.mouse_event(LEFTUP, 0, 0, 0, None)
        win.terminate()


if __name__ == '__main__':
    sys.exit(main())
