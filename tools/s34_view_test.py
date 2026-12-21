"""S3.4 visual raw-mouse fixture: no input injection, hooks, or network."""
import ctypes as ct
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk
import raw_probe as raw


def main():
    status = Path(sys.argv[1])
    duration = int(sys.argv[2])
    u = raw.user32
    w = raw.wt
    u.GetForegroundWindow.restype = w.HWND
    u.GetAncestor.argtypes = (w.HWND, w.UINT)
    u.GetAncestor.restype = w.HWND
    u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
        ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    u.CreateWindowExW.restype = w.HWND
    raw.kernel32.GetModuleHandleW.restype = w.HMODULE
    u.PeekMessageW.argtypes = (ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
    u.DefWindowProcW.restype = ct.c_ssize_t
    root = tk.Tk()
    root.title('S3.4 游戏鼠标测试')
    root.geometry('820x440+110+95')
    root.configure(bg='#0f172a')
    tk.Label(root, text='S3.4 游戏鼠标测试', bg='#0f172a', fg='white', font=('Microsoft YaHei UI', 19)).pack(pady=(12, 4))
    tk.Label(root, text='主控端按 F9 后，左右移动鼠标再急停。竖条只响应原始鼠标位移。', bg='#0f172a', fg='#cbd5e1', font=('Microsoft YaHei UI', 11)).pack()
    canvas = tk.Canvas(root, height=276, bg='#111827', highlightthickness=0)
    canvas.pack(fill='both', expand=True, padx=16, pady=8)
    label = tk.Label(root, bg='#0f172a', fg='#e2e8f0', font=('Microsoft YaHei UI', 11))
    label.pack(side='left', padx=16, pady=8)
    tk.Button(root, text='结束测试', command=root.destroy).pack(side='right', padx=16, pady=8)
    root.update_idletasks()
    top = u.GetAncestor(root.winfo_id(), 2)
    sink = u.CreateWindowExW(0, 'STATIC', 'S34 raw input', 0, 0, 0, 0, 0,
        raw.HWND_MESSAGE, None, raw.kernel32.GetModuleHandleW(None), None)
    if not sink:
        raise ct.WinError(ct.get_last_error())
    rid = raw.RAWINPUTDEVICE(1, 2, raw.RIDEV_INPUTSINK, sink)
    if not u.RegisterRawInputDevices(ct.byref(rid), 1, ct.sizeof(rid)):
        raise ct.WinError(ct.get_last_error())
    start = time.time()
    n = sx = sy = 0
    last = 0.0
    drawn = None
    canvas.create_text(12, 15, text='白条：自动移动    蓝条：鼠标输入', anchor='w', fill='white', tags='legend')
    white = canvas.create_rectangle(0, 30, 40, 86, fill='white', outline='')
    accel_marker = Path(__file__).resolve().parent.parent / 'state' / 'mouse_accel_backup.json'
    proc_type = ct.WINFUNCTYPE(ct.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    u.SetWindowLongPtrW.argtypes = (w.HWND, ct.c_int, ct.c_void_p)
    u.SetWindowLongPtrW.restype = ct.c_void_p
    u.CallWindowProcW.argtypes = (ct.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    u.CallWindowProcW.restype = ct.c_ssize_t
    old_proc = None
    @proc_type
    def raw_proc(hwnd, message, wp, lp):
        nonlocal n, sx, sy
        if message == raw.WM_INPUT and u.GetForegroundWindow() == top:
            buf = raw.RAWINPUT()
            size = w.UINT(ct.sizeof(buf))
            got = u.GetRawInputData(lp, raw.RID_INPUT, ct.byref(buf), ct.byref(size), ct.sizeof(raw.RAWINPUTHEADER))
            m = buf.mouse
            if got == ct.sizeof(buf) and buf.header.dwType == raw.RIM_TYPEMOUSE and not (m.usFlags & 1) and (m.lLastX or m.lLastY):
                n += 1
                sx += m.lLastX
                sy += m.lLastY
        return u.CallWindowProcW(old_proc, hwnd, message, wp, lp)
    old_proc = u.SetWindowLongPtrW(sink, -4, ct.cast(raw_proc, ct.c_void_p))
    if not old_proc:
        raise ct.WinError(ct.get_last_error())
    def report(state):
        data = dict(state=state, pid=os.getpid(), hwnd=top, started=start,
                    expires=start+duration, events=n, dx=sx, dy=sy)
        tmp = status.with_suffix('.tmp')
        tmp.write_text(json.dumps(data), encoding='ascii')
        try:
            tmp.replace(status)
        except PermissionError:
            pass
    def poll():
        nonlocal n, sx, sy, last, drawn
        now = time.time()
        if now >= start + duration:
            root.destroy()
            return
        focused = u.GetForegroundWindow() == top
        msg = w.MSG()
        for _ in range(256):
            if not u.PeekMessageW(ct.byref(msg), sink, 0, 0, 1):
                break
            u.DispatchMessageW(ct.byref(msg))
        width, height = canvas.winfo_width(), canvas.winfo_height()
        travel = max(1, width-56)
        phase = ((now-start)*245) % (2*travel)
        x = 8 + min(phase, 2*travel-phase)
        canvas.coords(white, x, 30, x+40, 84)
        view = (sx, width, height)
        if view != drawn:
            canvas.delete('blue')
            shift = -sx % 320
            for i in range(-4, width // 80 + 2):
                bx = i * 80 + shift
                canvas.create_rectangle(bx, 112, bx+32, height, fill=('#38bdf8' if i % 4 == 0 else '#334155'), outline='', tags='blue')
            canvas.create_line(width//2, (height+112)//2-18, width//2, (height+112)//2+18, fill='#f59e0b', width=3, tags='blue')
            drawn = view
        if now - last > 0.25:
            label.configure(text=f'{"xj-f 测试窗已获焦" if focused else "xj-f 未获焦：请点测试窗标题栏"}  |  {"已收到游戏模式信号" if accel_marker.exists() else "等待主控端 F9"}  |  位移事件 {n}', fg='#86efac' if focused and accel_marker.exists() else '#fbbf24')
            report('ready' if focused else 'visible')
            last = now
        root.after(8, poll)
    root.lift()
    root.focus_force()
    root.after(0, poll)
    try:
        root.mainloop()
    finally:
        report('closed')


if __name__ == '__main__':
    main()
