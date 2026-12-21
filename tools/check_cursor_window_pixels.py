"""Check actual viewer backbuffer pixels and OS cursor across resize/mode/display."""
import ctypes as c, json, os, socket, struct, subprocess as sp, sys, time
from ctypes import wintypes as w
from pathlib import Path
from tempfile import TemporaryDirectory
from check_display_tabs import U, ROOT, DEC, OPENER, root_windows, wait
from s52_cursor_probe import Cursor
from PIL import Image

U.ClientToScreen.argtypes=[w.HWND,c.POINTER(w.POINT)]
U.GetClientRect.argtypes=[w.HWND,c.POINTER(w.RECT)]
U.ShowWindow.argtypes=[w.HWND,c.c_int]
U.SetWindowPos.argtypes=[w.HWND,w.HWND,c.c_int,c.c_int,c.c_int,c.c_int,w.UINT]
U.GetForegroundWindow.restype=w.HWND
U.SetForegroundWindow.argtypes=[w.HWND]

def check(folder, exe):
    old=w.POINT(); U.GetCursorPos(c.byref(old))
    viewer=h=None
    def get(path):
        with OPENER.open('http://127.0.0.1:28960/'+path,timeout=.5) as r: return json.load(r)
    pixels=bytes((173,4,251,255))*37*23
    sid=0x4517
    shape=struct.pack('<IBIIHHHhhI',0x43555253,1,sid,1,37,23,148,4,6,len(pixels))+pixels
    pos=struct.pack('<IBhhBI',0x43555253,2,900,495,1,sid)
    with socket.socket() as server,(folder/'host.log').open('wb') as hl,(folder/'viewer.log').open('wb') as vl:
        server.bind(('127.0.0.1',0)); server.listen(); server.settimeout(8)
        host=sp.Popen([sys.executable,'-u','tools/native_stream.py','--warm-displays','--encoder',
            'spikes/005-video/cpp/vplenc/bin/vplenc-cursor-v27.exe','--port','28960','--udp-port','28961',
            '--cursor-port','0','--output-file',str(folder/'output.txt'),'--log',str(folder/'encoder')],cwd=ROOT,stdout=hl,stderr=hl,creationflags=sp.CREATE_NO_WINDOW)
        try:
            assert wait(lambda: get('outputs')['count']==2,5)
            viewer=sp.Popen([str(exe),'--udp','127.0.0.1:28961','--control','127.0.0.1:28960',
                '--cursor-host','127.0.0.1:'+str(server.getsockname()[1]),'--seconds','33','--w','700','--h','450',
                '--x','120','--y','110','--dump-dir',str(folder),'--dump-every','1'],cwd=DEC.parent,
                stdout=vl,stderr=vl,creationflags=sp.CREATE_NO_WINDOW,env=dict(os.environ,RTC_TEST_EXCLUDE_VIEWER='1'))
            conn,_=server.accept()
            with conn:
                conn.sendall(shape+pos)
                h=wait(lambda: next((h for h,p in root_windows() if p==viewer.pid),None),8)
                U.SetForegroundWindow(h)
                def key(v): assert U.PostMessageW(h,0x100,v,0)
                sequence=0
                def sample(output,mode,maximized):
                    nonlocal sequence
                    U.ShowWindow(h,3 if maximized else 9)
                    U.SetWindowPos(h,w.HWND(-1),0,0,0,0,0x0003)
                    time.sleep(.28)
                    rect=w.RECT(); assert U.GetClientRect(h,c.byref(rect))
                    cx,cy=rect.right//2,rect.bottom//2
                    p=w.POINT(cx,cy); assert U.ClientToScreen(h,c.byref(p)); assert U.SetCursorPos(p.x,p.y)
                    assert U.GetAncestor(U.WindowFromPoint(p),2)==h, ('viewer not under mouse',p.x,p.y,U.WindowFromPoint(p),h)
                    floor=max((int(f.stem) for f in folder.glob('*.bmp')),default=-1)
                    sequence+=1
                    tag=sid+sequence
                    color=(251,4+sequence*7,173)
                    tagged=bytes((color[2],color[1],color[0],255))*37*23
                    conn.sendall(struct.pack('<IBIIHHHhhI',0x43555253,1,tag,1,37,23,148,4,6,len(tagged))+tagged+
                                 struct.pack('<IBhhBI',0x43555253,2,900,495,1,tag))
                    def read():
                        for f in sorted(folder.glob('*.bmp'),reverse=True)[:4]:
                            if int(f.stem)<=floor: continue
                            try:
                                with Image.open(f) as im:
                                    if im.size!=(rect.right,rect.bottom): continue
                                    area=(max(0,cx-180),max(0,cy-130),min(im.width,cx+180),min(im.height,cy+130))
                                    cut=im.crop(area).convert('RGB')
                                    points=[(i%cut.width+area[0],i//cut.width+area[1]) for i,k in enumerate(cut.get_flattened_data()) if k==color]
                            except OSError: continue
                            if points: return points
                    pts=wait(read,2.5)
                    assert pts, f'cursor pixels missing: screen={output+1} mode={mode} maximized={maximized}'
                    x0=min(x for x,y in pts); y0=min(y for x,y in pts)
                    size=(max(x for x,y in pts)-x0+1,max(y for x,y in pts)-y0+1,len(pts))
                    assert size==(37,23,851), (output,mode,maximized,size)
                    if mode=='local': assert (x0+4,y0+6)==(cx,cy), (x0,y0,cx,cy)
                    ci=Cursor(c.sizeof(Cursor)); assert U.GetCursorInfo(c.byref(ci)); assert not ci.handle or not(ci.flags&1), 'duplicate OS pointer'
                    print(f'PASS output={output+1} {mode} {rect.right}x{rect.bottom}: 37x23 pixels, no OS cursor',flush=True)
                    for f in folder.glob('*.bmp'):
                        try: f.unlink()
                        except OSError: pass
                for mode in ('local','remote'):
                    if mode=='remote': key(0x77); time.sleep(.2)
                    for output in (0,1):
                        if get('outputs')['current'] != output:
                            key(0x7B); assert wait(lambda: get('outputs')['current']==output,3); time.sleep(.4)
                        for maximized in (False,True): sample(output,mode,maximized)
        finally:
            if h: U.PostMessageW(h,0x10,0,0)
            if viewer:
                try: viewer.wait(timeout=4)
                except sp.TimeoutExpired: viewer.kill(); viewer.wait(timeout=4)
            U.SetCursorPos(old.x,old.y)
            sp.run(['taskkill.exe','/PID',str(host.pid),'/T','/F'],capture_output=True); host.wait(timeout=5)
            for f in ('host.log','viewer.log'):
                ss=(folder/f).read_text(encoding='utf8',errors='replace').splitlines()
                print('\n'.join([x for x in ss if any(k in x for k in ('resized','FATAL','mode','WGC','Pointer','decode_mode'))][-12:]))

if __name__=='__main__':
    U.SetProcessDpiAwarenessContext.argtypes=[w.HANDLE]
    U.SetProcessDpiAwarenessContext(w.HANDLE(-4))
    with TemporaryDirectory(dir=ROOT/'tmp/run',ignore_cleanup_errors=True) as td:
        check(Path(td),Path(sys.argv[1]).resolve() if len(sys.argv)>1 else DEC)
