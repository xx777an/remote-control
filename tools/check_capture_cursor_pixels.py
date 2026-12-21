"""Test whether DXGI already contains the arrow, before our video compositor.

Uses two temporary solid windows, moves the pointer without clicking, and restores it.
Run only on an idle interactive capture host.
"""
import ctypes as c
from ctypes import wintypes as w

import sys
import time
import tkinter as tk

from s52_cursor_probe import Cursor, ROOT, u, system_shape
from activate_daily_host import get
from input_server import dxgi_output_rect
sys.path.insert(0, str(ROOT / 'spikes/005-video'))
from pipeline_spike import Duplicator


class WgcPixels:
    def __init__(self, rect, dll):
        self.output_rect = rect
        self.output_name = 'WGC'
        self.dll = c.CDLL(dll)
        self.dll.start.argtypes = [c.c_int, c.c_int]
        self.dll.start.restype = c.c_void_p
        self.dll.stop.argtypes = [c.c_void_p]
        self.dll.grab.argtypes = [c.c_void_p, c.c_uint, c.c_uint, c.c_void_p]
        l,t,r,b = rect
        self.width, self.height = r-l,b-t
        self.buf = c.create_string_buffer(self.width*self.height*4)
        self.handle = self.dll.start(l+1,t+1)
        assert self.handle, 'start WGC failed'

    def grab(self, timeout):
        for _ in range(timeout//10):
            n = self.dll.grab(self.handle,self.width,self.height,self.buf)
            assert n >= 0, f'WGC read failed: {n}'
            if n: return {'buffer': self.buf, 'pitch': self.width*4}
            time.sleep(.01)

    def close(self):
        self.dll.stop(self.handle)


def check(root, output):
    if len(sys.argv) > 1 and (output == 1 or '--all' in sys.argv):
        x,y,wid,hei = dxgi_output_rect(output)
        dup = WgcPixels((x,y,x+wid,y+hei), sys.argv[1])
    else:
        dup = Duplicator(output=output)
    try:
        left, top, right, bottom = dup.output_rect
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes('-topmost', True)
        base = '#2860a0'
        win.configure(bg=base, cursor='arrow')
        marker = tk.Frame(win, bg='#000000')
        marker.place(x=15, y=15, width=20, height=20)
        root.update()
        hwnd = u.GetAncestor(w.HWND(win.winfo_id()), 2)
        assert u.SetWindowPos(w.HWND(hwnd), w.HWND(-1), left+100, top+95, 320, 220, 0x0010 | 0x0040)
        x, y = 235, 200
        def snap(cursor, dx, color):
            win.configure(cursor=cursor)
            assert u.GetAncestor(u.WindowFromPoint(w.POINT(left+x+dx, top+y)), 2) == hwnd
            assert u.SetCursorPos(left+x+dx, top+y)
            for _ in range(8):
                root.update(); time.sleep(.02)
            ci = Cursor(c.sizeof(Cursor))
            assert u.GetCursorInfo(c.byref(ci))
            # Tk's 'none' can use a visible but fully transparent cursor handle.
            shape = system_shape() if cursor == 'arrow' else [hex(ci.handle or 0)]
            marker.configure(bg=color)
            root.update()
            bgr = bytes.fromhex(color[5:7] + color[3:5] + color[1:3])
            for _ in range(9):
                f = dup.grab(100)
                if not f:
                    continue
                buf, pitch = f['buffer'], f['pitch']
                m = 119*pitch + 123*4
                if buf[m:m+3] != bgr:
                    continue
                return [buf[j*pitch+i*4:j*pitch+i*4+3] for j in range(y-8,y+72)
                        for i in range(x-8,x+172)], shape
            raise RuntimeError('no DXGI frame with new marker')
        def bbox(a,b):
            p = [(i%180-8,i//180-8) for i,(x,y) in enumerate(zip(a,b)) if x != y]
            if not p: return None
            return min(x for x,y in p),min(y for x,y in p),max(x for x,y in p),max(y for x,y in p),len(p)
        a, hidden1 = snap('none', 0, '#113355')
        assert all(px == bytes.fromhex('a06028') for px in a), 'test target not a flat background'
        b, s1 = snap('arrow', 0, '#335577')
        d, s2 = snap('arrow', 85, '#557799')
        e, hidden2 = snap('none', 85, '#7799bb')
        assert a == e and s1 == s2 and hidden1 == hidden2 and hidden1[0] != s1[0]
        print(f'output={output} {dup.output_name} rect={dup.output_rect}: Windows={s1}; '
              f'arrow offsets 0/85: raster diff={bbox(a,b)}/{bbox(a,d)}', flush=True)
        return bbox(a,b), bbox(a,d)
    finally:
        dup.close()
        if 'win' in locals(): win.destroy(); root.update()


if __name__ == '__main__':
    assert get('warm-status') == {}, 'daily capture in use'
    u.SetProcessDPIAware()
    old = w.POINT()
    assert u.GetCursorPos(c.byref(old))
    root = tk.Tk()
    root.withdraw()
    try:
        outputs = [int(a.split('=')[1]) for a in sys.argv if a.startswith('--output=')] or [0,1]
        results = [check(root,i) for i in outputs]
        assert not any(any(pair) for pair in results), 'DXGI frame already contains pointer pixels'
    finally:
        root.destroy()
        u.SetCursorPos(old.x,old.y)
