"""Fullscreen harmless target for S3.4. No hooks, injection, or network."""
import ctypes as c
import ctypes.wintypes as w
import json
from pathlib import Path
import sys
import time
import tkinter as tk


def main():
    status = Path(sys.argv[1])
    duration = int(sys.argv[2])
    selftest = '--selftest' in sys.argv
    u = c.windll.user32
    u.SetProcessDPIAware()
    u.GetForegroundWindow.restype = w.HWND
    u.GetAncestor.argtypes = (w.HWND, w.UINT)
    u.GetAncestor.restype = w.HWND
    u.GetCursorPos.argtypes = (c.POINTER(w.POINT),)
    root = tk.Tk()
    root.title('S3.4 鼠标越界测试')
    width, height = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f'{width}x{height}+0+0')
    root.attributes('-fullscreen', True)
    root.attributes('-topmost', True)
    cv = tk.Canvas(root, bg='#9a410e', highlightthickness=0)
    cv.pack(fill='both', expand=True)
    root.update_idletasks()
    top = u.GetAncestor(root.winfo_id(), 2)
    box = (width//4, height//4, width*3//4, height*3//4)
    cv.create_rectangle(*box, fill='#124378', outline='#56a9ff', width=4)
    cv.create_text(width//2, height//8, text='橙区：模拟桌面（不会打开任何程序）', fill='white', font=('Microsoft YaHei UI', 24))
    cv.create_text(width//2, height//2, text='蓝区：模拟游戏窗口', fill='white', font=('Microsoft YaHei UI', 27))
    cv.create_text(width//2, height//2+58, text='先只移动鼠标，不要点击。', fill='white', font=('Microsoft YaHei UI', 18))
    frontier = cv.create_text(width//2, height*7//8, fill='white', font=('Microsoft YaHei UI', 22), text='')
    dot = cv.create_oval(0, 0, 0, 0, fill='#eaff30', outline='black', width=2)
    tk.Button(root, text='结束测试', command=root.destroy).place(relx=.98, rely=.96, anchor='se')
    end = time.monotonic() + duration
    marker = Path(__file__).resolve().parent.parent / 'state' / 'mouse_accel_backup.json'
    hits = dict(blue=0, orange=0, game_blue=0, game_orange=0)
    seen_game_orange = False
    last = None
    def section(x,y):
        if not (0 <= x < width and 0 <= y < height):
            return 'offscreen'
        a,b,d,e = box
        return 'blue' if a <= x < d and b <= y < e else 'orange'
    def publish(name, region):
        tmp = status.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(state=name, hwnd=top, hover=region,
            focus=u.GetForegroundWindow() == top, game=marker.exists(),
            game_hover_orange=seen_game_orange, hits=hits)), encoding='ascii')
        try:
            tmp.replace(status)
        except PermissionError:
            pass
    def click(ev):
        zone = section(ev.x, ev.y)
        if zone in ('blue', 'orange'):
            hits[zone] += 1
            if marker.exists():
                hits['game_'+zone] += 1
            publish('ready', zone)
    cv.bind('<ButtonPress-1>', click)
    def tick():
        nonlocal last, seen_game_orange
        if time.monotonic() >= end:
            root.destroy()
            return
        p = w.POINT()
        u.GetCursorPos(c.byref(p))
        x,y = p.x-cv.winfo_rootx(), p.y-cv.winfo_rooty()
        zone = section(x,y)
        game = marker.exists()
        focused = u.GetForegroundWindow() == top
        if game and focused and zone == 'orange':
            seen_game_orange = True
        screen_state = x,y,zone,game,focused,tuple(hits.values())
        if screen_state != last:
            cv.coords(dot, x-8,y-8,x+8,y+8)
            name = {'blue':'蓝区','orange':'橙区','offscreen':'屏外'}[zone]
            cv.itemconfigure(frontier, text=f'{"游戏模式信号已收到" if game else "等 F9"} · 指针在{name} · 左键点击 蓝 {hits["blue"]} / 橙 {hits["orange"]}' + ('' if focused else ' · 未获焦'))
            publish('ready', zone)
            last = screen_state
        root.after(25, tick)
    root.lift()
    root.focus_force()
    if selftest:
        def check():
            cv.event_generate('<ButtonPress-1>', x=width//2, y=height//2)
            cv.event_generate('<ButtonPress-1>', x=10,y=10)
            assert hits['blue'] == hits['orange'] == 1, hits
            root.destroy()
        root.after(80, check)
    root.after(0, tick)
    try:
        root.mainloop()
    finally:
        publish('closed', last[2] if last else '')


if __name__ == '__main__':
    main()
