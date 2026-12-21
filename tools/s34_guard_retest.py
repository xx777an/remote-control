"""Two real window targets for S3.4; never injects input."""
import ctypes as c
import ctypes.wintypes as w
import json
from pathlib import Path
import sys
import time
import tkinter as tk

u = c.windll.user32
u.SetProcessDPIAware()
u.GetForegroundWindow.restype = w.HWND
u.GetAncestor.argtypes = (w.HWND, w.UINT)
u.GetAncestor.restype = w.HWND
u.WindowFromPoint.argtypes = (w.POINT,)
u.WindowFromPoint.restype = w.HWND
u.GetCursorPos.argtypes = (c.POINTER(w.POINT),)
status = Path(sys.argv[1])
marker = Path(__file__).resolve().parent.parent / 'state' / 'mouse_accel_backup.json'
root = tk.Tk()
root.title('S3.4 越界复验 - 模拟桌面')
width,height = root.winfo_screenwidth(),root.winfo_screenheight()
root.attributes('-fullscreen', True)
root.attributes('-topmost', True)
back = tk.Canvas(root, bg='#9a410e', highlightthickness=0)
back.pack(fill='both', expand=True)
back.create_text(width//2,height//8,text='橙区：模拟桌面（没有真实图标）',fill='white',font=('Microsoft YaHei UI', 25))
info = back.create_text(width//2,height*7//8,text='',fill='white',font=('Microsoft YaHei UI', 20))
front = tk.Toplevel(root, bg='#124378')
front.title('S3.4 越界复验 - 模拟游戏')
front.geometry(f'{width//2}x{height//2}+{width//4}+{height//4}')
front.overrideredirect(True)
front.attributes('-topmost', True)
blue = tk.Canvas(front,bg='#124378',highlightthickness=0)
blue.pack(fill='both',expand=True)
blue.create_text(width//4,height//4-40,text='蓝区：模拟游戏窗口',fill='white',font=('Microsoft YaHei UI', 25))
blue.create_text(width//4,height//4+30,text='F9 后蓝区和橙区各点一次',fill='white',font=('Microsoft YaHei UI', 20))
dots = [cv.create_oval(0,0,0,0,fill='#eaff30',outline='black',width=2) for cv in (back,blue)]
tk.Button(root,text='结束测试',command=root.destroy).place(relx=.98,rely=.96,anchor='se')
root.update()
front.lift()
front.focus_force()
root.update()
handles = [u.GetAncestor(cv.winfo_id(),2) for cv in (back,blue)]
assert all(handles) and handles[0] != handles[1], handles

def hit(x,y):
    h = u.WindowFromPoint(w.POINT(x,y))
    return u.GetAncestor(h,2) if h else None

assert hit(width//2,height//2) == handles[1] and hit(25,25) == handles[0], handles
hits = dict(blue=0, orange=0, game_blue=0, game_orange=0)
seen_game_orange = False
started = time.time()
end = time.monotonic()+int(sys.argv[2])
last = None

def publish(state, zone):
    tmp = status.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(state=state, hwnd=handles[0], target=handles[1],
        focus=u.GetForegroundWindow()==handles[1], hover=zone, game=marker.exists(),
        game_hover_orange=seen_game_orange, hits=hits, expires=started+int(sys.argv[2]))), encoding='ascii')
    try:
        tmp.replace(status)
    except PermissionError:
        pass


def click(zone):
    hits[zone] += 1
    if marker.exists():
        hits['game_'+zone] += 1
    publish('ready', zone)

back.bind('<ButtonPress-1>',lambda _:click('orange'))
blue.bind('<ButtonPress-1>',lambda _:click('blue'))


def tick():
    global last,seen_game_orange
    if time.monotonic()>=end:
        root.destroy()
        return
    p=w.POINT()
    u.GetCursorPos(c.byref(p))
    where=hit(p.x,p.y)
    zone='blue' if where==handles[1] else 'orange' if where==handles[0] else 'other'
    game=marker.exists()
    focused=u.GetForegroundWindow()==handles[1]
    if game and focused and zone=='orange':
        seen_game_orange=True
    state=p.x,p.y,zone,game,focused,tuple(hits.values())
    if state!=last:
        for cv,dot,col in zip((back,blue),dots,('orange','blue')):
            x,y=p.x-cv.winfo_rootx(),p.y-cv.winfo_rooty()
            cv.coords(dot,x-8,y-8,x+8,y+8)
            cv.itemconfigure(dot,state='normal' if zone==col else 'hidden')
        back.itemconfigure(info,text=f'{"游戏模式" if game else "等待 F9"} · 左键计数：蓝 {hits["game_blue"]} / 橙 {hits["game_orange"]}' + ('' if focused else ' · 蓝窗未获焦'))
        publish('ready', zone)
        last=state
    root.after(25,tick)

root.after(0,tick)
try:
    root.mainloop()
finally:
    publish('closed',last[2] if last else '')
