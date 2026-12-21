"""Same drag test with Notepad (native app) instead of Tk, to tell a setting problem
from an app that simply does not repaint during a move loop.

Notepad's client area is light; while dragging, sample the pixel inside the window at
its new position. Light -> the body was painted during the drag (full drag).
"""
import ctypes, ctypes.wintypes as wt, subprocess, sys, time
from pathlib import Path
from PIL import ImageGrab

user32 = ctypes.WinDLL('user32')
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.mouse_event.argtypes = (wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p)
LEFTDOWN, LEFTUP = 0x0002, 0x0004


def px(x, y):
    return ImageGrab.grab(bbox=(x, y, x + 1, y + 1)).getpixel((0, 0))[:3]


def main():
    txt = Path(__file__).resolve().parent.parent / 'state' / 'drag_sample.txt'
    txt.parent.mkdir(parents=True, exist_ok=True)
    txt.write_text('\n'.join(f'line {i} of the drag sample' for i in range(60)), encoding='utf-8')
    proc = subprocess.Popen(['notepad.exe', str(txt)])
    try:
        time.sleep(3.0)
        # bring it to a known place with Win+Left/Right is unreliable; instead move it
        hwnd = user32.FindWindowW('Notepad', None) or user32.FindWindowW(None, txt.name + ' - Notepad')
        print('notepad hwnd', hwnd)
        if not hwnd:
            print('ABORT: notepad window not found')
            return 2
        user32.SetWindowPos(hwnd, None, 300, 300, 700, 500, 0x0040)
        time.sleep(0.8)
        before = px(500, 400)
        print('client pixel before drag', before)
        user32.SetCursorPos(500, 312)          # title bar
        time.sleep(0.2)
        user32.mouse_event(LEFTDOWN, 0, 0, 0, None)
        for i in range(1, 11):
            user32.SetCursorPos(500 + 25 * i, 312)
            time.sleep(0.03)
        time.sleep(0.4)
        moved = px(500 + 250, 400)
        origin = px(500, 400)
        user32.mouse_event(LEFTUP, 0, 0, 0, None)
        time.sleep(0.4)
        after = px(500 + 250, 400)
        print('mid-drag new spot', moved, '| old spot', origin, '| after drop', after)
        lit = sum(moved) > 200
        print('VERDICT:', 'FULL (notepad body painted during drag)' if lit
              else 'OUTLINE ONLY (notepad body not painted during drag)')
        return 0 if lit else 1
    finally:
        user32.mouse_event(LEFTUP, 0, 0, 0, None)
        proc.terminate()


if __name__ == '__main__':
    sys.exit(main())
