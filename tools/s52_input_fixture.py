"""Temporary S5.2 test window. Records counts, never logs typed text or injects input."""
import ctypes as ct
import ctypes.wintypes as wt
import json
from pathlib import Path
import sys
import tkinter as tk

path = Path(sys.argv[1])
root = tk.Tk()
root.title('S5.2 键鼠测试')
root.geometry('900x510+130+100')
root.configure(bg='#17263c')
tk.Label(root, text='S5.2 键鼠测试 · 在下方列表滚轮向下，再向上', fg='white', bg='#17263c', font=('Microsoft YaHei UI', 19)).pack(pady=10)
label = tk.Label(root, fg='white', bg='#17263c', font=('Microsoft YaHei UI', 15))
label.pack(pady=5)
tk.Button(root, text='结束测试', command=root.destroy).pack(side='bottom', pady=5)
text = tk.Text(root, font=('Microsoft YaHei UI', 15), wrap='none', undo=False)
text.pack(fill='both', expand=True, padx=12, pady=8)
for i in range(1,81):
    text.insert('end', f'{i:02}  S5.2 · 滚轮测试行\n')
text.yview_moveto(.35)
text.focus_set()
u = ct.windll.user32
u.GetAncestor.argtypes = (wt.HWND, wt.UINT)
u.GetAncestor.restype = wt.HWND
u.GetForegroundWindow.restype = wt.HWND
root.update_idletasks()
hwnd = u.GetAncestor(root.winfo_id(), 2)
counts = dict(up=0, down=0, ctrl_a=0)

def report(state):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(state=state, hwnd=hwnd, focus=u.GetForegroundWindow()==hwnd, **counts)), encoding='ascii')
    try:
        tmp.replace(path)
    except PermissionError:
        pass

def display():
    label.configure(text=f'滚轮 ↑ {counts["up"]} / ↓ {counts["down"]}  ·  Ctrl+A {counts["ctrl_a"]}')
    report('ready')

def wheel(event):
    if not event.delta:
        return
    direction = 'up' if event.delta > 0 else 'down'
    counts[direction] += 1
    text.yview_scroll(-3 if event.delta > 0 else 3, 'units')
    display()
    return 'break'

def select_all(_):
    text.tag_add('sel', '1.0', 'end-1c')
    counts['ctrl_a'] += 1
    display()
    return 'break'

text.bind('<MouseWheel>', wheel)
text.bind('<Control-a>', select_all)
text.bind('<Control-A>', select_all)
root.lift()
root.focus_force()
text.focus_set()
root.after(100, display)
root.after(int(sys.argv[2])*1000, root.destroy)
if '--selftest' in sys.argv:
    def selftest():
        text.event_generate('<MouseWheel>',delta=-120)
        text.event_generate('<MouseWheel>',delta=120)
        text.event_generate('<Control-KeyPress-a>')
        root.destroy()
    root.after(250,selftest)
try:
    root.mainloop()
finally:
    report('closed')
