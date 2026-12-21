"""Temporarily verify DXGI and input screen order with the existing MTT VDD."""
import ctypes as c
import json
from pathlib import Path
import socket
import sys
import time
import tkinter as tk
import urllib.request
import input_server as inp
import vdd2 as vdd

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / 'tmp/run'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def get(path):
    with OPENER.open('http://127.0.0.1:8860/'+path, timeout=2) as response:
        return json.load(response)

def wait(fn, sec=12):
    until = time.monotonic()+sec
    while time.monotonic()<until:
        try:
            result = fn()
            if result:
                return result
        except OSError:
            pass
        time.sleep(.2)
    raise RuntimeError('wait timeout')

def rects():
    return [v for i in range(4) if (v:=inp.output_rect(i))]

def last_dxgi():
    log=(RUN/'encoder.log').read_text(errors='replace')
    lines=[x for x in log.splitlines() if x.startswith('DXGI rect=')]
    if lines:
        l,t,r,b=map(int,lines[-1].split()[1].split('=')[1].split(','))
        return (l,t,r-l,b-t)

def select(n):
    get('output?n='+str(n))
    time.sleep(2.7)
    wait(lambda:get('outputs')['current']==n)
    try:
        return wait(last_dxgi, 10)
    except RuntimeError:
        print('capture diagnostic:', (RUN/'encoder.log').read_text(errors='replace')[:3500],flush=True)
        raise

def human_target(negative, switch_only=False):
    root=tk.Tk()
    root.title('xj-f 左侧副屏 · 点击测试')
    root.attributes('-topmost', True)
    root.geometry('540x320+0+0')
    hits=[]
    status=RUN/'s52-human.json'
    end=time.time()+480
    def save(state):
        tmp=status.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(state=state,hwnd=hwnd,expires=end,hits=hits)),encoding='ascii')
        tmp.replace(status)
    def click(event):
        if hits or get('outputs')['current'] != 1 or last_dxgi()!=negative:
            return
        hits.append([event.x_root,event.y_root])
        label.configure(text='左屏点击收到')
        save('clicked')
        root.after(5000,root.destroy)
    label=tk.Button(root,text=('xj-f 左侧副屏\n\nF12 切屏测试' if switch_only else 'xj-f 左侧副屏\n\n点这里测试'),font=('Microsoft YaHei UI',25),bg='#1469a4',fg='white')
    label.pack(fill='both',expand=True)
    if not switch_only:
        label.bind('<ButtonPress-1>',click)
    root.update()
    u=inp.user32
    hwnd=u.GetAncestor(root.winfo_id(),2)
    u.SetWindowPos.argtypes=(c.c_void_p,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_int,c.c_uint)
    u.IsWindowVisible.argtypes=(c.c_void_p,)
    assert u.SetWindowPos(hwnd,c.c_void_p(-1),-1230,370,540,320,0x50)
    root.update()
    p=inp._win.POINT(-960,530)
    assert u.IsWindowVisible(hwnd) and u.GetAncestor(u.WindowFromPoint(p),2)==hwnd
    save('ready')
    print('HUMAN_READY',hwnd,flush=True)
    root.after(480000,root.destroy)
    root.mainloop()
    save('closed')

def main():
    base = get('outputs')
    assert base == {'count':1,'current':0} and rects()==[(0,0,1920,1080)] and not vdd.find_display()[1]
    assert not (ROOT/'state/mouse_accel_backup.json').exists()
    original=None
    root=None
    try:
        assert vdd._pnp('enable')==0
        name=wait(lambda: vdd.find_display()[0] if vdd.find_display()[1] else None,20)
        original=vdd.current(name)
        assert original
        print('initial virtual mode',original,flush=True)
        assert vdd.set_mode(name,1920,1080,60,-1920,0)==0
        negative=(-1920,0,1920,1080)
        order=wait(lambda: rects() if len(rects())==2 and negative in rects() else None)
        print('input enum:',order,flush=True)
        if '--human' in sys.argv or '--switch-human' in sys.argv:
            assert order[1]==negative and get('outputs')=={'count':2,'current':0}
            human_target(negative, switch_only='--switch-human' in sys.argv)
            return
        chosen=select(1)
        print('index=1 capture rect:',chosen, 'input rect:',order[1],flush=True)
        if chosen!=order[1]:
            print('MISMATCH: same index selects different physical outputs; click skipped',flush=True)
        else:
            if chosen!=negative:
                chosen=select(0)
            if chosen!=negative:
                raise RuntimeError('left capture output not selected')
            else:
                root=tk.Tk()
                root.title('Hermes S5.2 negative-coordinate target')
                root.attributes('-topmost', True)
                root.geometry('510x310+0+0')
                w=tk.Label(root,text='S5.2 test target');w.pack(fill='both',expand=True)
                root.update(); u=inp.user32
                hwnd=u.GetAncestor(root.winfo_id(),2)
                u.SetWindowPos.argtypes=(c.c_void_p,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_int,c.c_uint)
                assert u.SetWindowPos(hwnd,c.c_void_p(-1),-1210,395,510,310,0x40)
                root.focus_force();root.update()
                u.SetForegroundWindow.argtypes=(c.c_void_p,)
                u.SetForegroundWindow(hwnd)
                root.update()
                hits=[]
                root.bind_all('<ButtonPress-1>',lambda ev:hits.append((ev.x_root,ev.y_root)))
                expected=(-961,539)
                with socket.create_connection(('127.0.0.1',8850),2) as conn:
                    conn.sendall(b'p 5000 5000\n');time.sleep(.25);root.update()
                    p=inp._win.POINT();assert u.GetCursorPos(c.byref(p))
                    print('position:',(p.x,p.y),'expected:',expected,flush=True)
                    hit=u.GetAncestor(u.WindowFromPoint(p),2)
                    r=inp._win.RECT()
                    u.GetWindowRect.argtypes=(c.c_void_p,c.POINTER(inp._win.RECT))
                    u.GetWindowRect(hwnd,c.byref(r))
                    fg=u.GetForegroundWindow()
                    print('target/foreground/hit',hwnd,fg,hit,'bounds',(r.left,r.top,r.right,r.bottom),flush=True)
                    assert (p.x,p.y)==expected and fg==hwnd and hit==hwnd
                    conn.sendall(b'b 0 d\nb 0 u\n');time.sleep(.2);root.update()
                    assert hits==[expected],hits
                    print('CLICK_PASS',hits,flush=True)
    finally:
        if root is not None:
            root.destroy()
        name,active=vdd.find_display()
        try:
            if '--switch-human' in sys.argv and get('outputs')['current'] != 0:
                select(0)
            if name and active and original:
                print('restore mode rc',vdd.set_mode(name,*original),flush=True)
        finally:
            print('disable rc',vdd._pnp('disable'),flush=True)
        wait(lambda:rects()==[(0,0,1920,1080)] and not vdd.find_display()[1],20)
        out=wait(lambda:get('outputs'),15)
        if out['current']!=0:
            select(0)
        print('RESTORED',get('outputs'),rects(),get('stats')['done'],flush=True)

if __name__=='__main__':
    main()
