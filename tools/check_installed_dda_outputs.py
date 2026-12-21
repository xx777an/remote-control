"""Interactive desktop DDA acceptance. Never writes or exports desktop pixels."""
import ast, ctypes as c, ctypes.wintypes as w, hashlib, http.server, json, os, re, struct, subprocess as sp, sys, threading, time, traceback, uuid
from pathlib import Path
from types import SimpleNamespace
A=Path(r'C:\rtc-numeric\RemoteClientLanTrial'); D=Path(sys.argv[1]); sys.path.insert(0,str(A/'engine/tools'))
from input_server import output_rect
U=c.windll.user32; G=c.windll.gdi32
U.SetProcessDpiAwarenessContext(c.c_void_p(-4)); U.CreateWindowExW.restype=w.HWND; U.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID]; U.GetDC.argtypes=[w.HWND];U.GetDC.restype=w.HDC;U.FillRect.argtypes=[w.HDC,c.POINTER(w.RECT),w.HBRUSH];G.CreateSolidBrush.restype=w.HBRUSH;G.DeleteObject.argtypes=[w.HANDLE];U.ReleaseDC.argtypes=[w.HWND,w.HDC];U.DestroyWindow.argtypes=[w.HWND]
flags=sp.CREATE_NO_WINDOW
src=ast.parse((A/'engine/tools/native_stream.py').read_bytes());fn=next(n for n in src.body if isinstance(n,ast.FunctionDef) and n.name=='encoder_command'); ns={'a':SimpleNamespace(encoder=A/'viewer/vplenc-combined.exe',seconds=4,kbps=8000,fps=30)};exec(compile(ast.Module([fn],[]),'installed','exec'),ns)
class Idle(c.Structure): _fields_=[('size',w.UINT),('tick',w.DWORD)]
def pos():
    p=w.POINT();U.GetCursorPos(c.byref(p));return p.x,p.y

def run(idx,r):
    left,top,width,height=r; ox,oy=96,96;xp,yp=left+ox,top+oy; win=U.CreateWindowExW(0x08000088,'STATIC','DDA capture test',0x80000000,xp,yp,128,96,None,None,None,None);assert win
    U.ShowWindow(w.HWND(win),8);U.UpdateWindow(w.HWND(win)); old=pos();target=(xp+60,yp+32); idle=Idle(c.sizeof(Idle),0);U.GetLastInputInfo(c.byref(idle));idle_ms=(c.windll.kernel32.GetTickCount()-idle.tick)&0xffffffff; placed=False; untouched=True; started=time.monotonic()
    pointer_file=D/'pointer-off';pointer_file.write_text('0'); cmd=ns['encoder_command'](idx)+['--pointer-file',str(pointer_file)];assert cmd[cmd.index('--capture')+1]=='dxgi'
    def paint(step):
        dc=U.GetDC(win); rect=w.RECT(0,0,128,96);gray=105 if step%2 else 165;br=G.CreateSolidBrush(gray*0x010101);U.FillRect(dc,c.byref(rect),br);U.ReleaseDC(win,dc);G.DeleteObject(br);G.GdiFlush()
    try:
        paint(0); p=sp.Popen(cmd,stdout=sp.PIPE,stderr=sp.PIPE,creationflags=flags);outputs=[]
        def collect():outputs.append(p.communicate())
        t=threading.Thread(target=collect);t.start();step=0
        # Place the cursor only on an idle desktop. Never click, and never override a user's move.
        if idle_ms>8000 and U.WindowFromPoint(w.POINT(*target))==win:placed=bool(U.SetCursorPos(*target))
        try:
            while t.is_alive() and time.monotonic()-started<11:
                paint(step);step+=1
                if placed and pos()!=target:untouched=False
                time.sleep(.095)
        finally:
            if t.is_alive():p.kill()
            t.join(5)
    finally:
        if placed and untouched and pos()==target:U.SetCursorPos(*old)
        U.DestroyWindow(win)
    log,wire=outputs[0];ls=log.decode('utf8','replace').splitlines(); summary={'output':idx,'size':[width,height],'encoder_rc':p.returncode,'path':[l for l in ls if re.search('capture source|DXGI rect|WGC output|Duplica.*failed|FATAL|encoder: |encode target|using adapter|WGC on',l,re.I)][-8:]}; off=0;aus=[]
    while off+12<=len(wire):
        n,pts=struct.unpack_from('<IQ',wire,off);off+=12
        if n>8<<20 or off+n>len(wire):break
        if n:aus.append(wire[off:off+n]);off+=n
    summary['encoded']=len(aus)
    if not aus:
        summary['tail']=ls[-5:];return summary
    dec=sp.run([str(A/'features/ffmpeg.exe'),'-v','error','-threads','2','-f','h264','-i','pipe:0','-vf',f'crop=128:96:{ox}:{oy},format=gray','-f','rawvideo','pipe:1'],input=b''.join(aus),capture_output=True,timeout=20,creationflags=flags);out=dec.stdout;sz=128*96;levels=[];arrows=[]
    for off in range(0,len(out)-sz+1,sz):
        pix=out[off:off+sz];bg=pix[16*128+16];levels.append(0 if 96<=bg<=114 else 1 if 155<=bg<=175 else -1);arrows.append(sum(abs(pix[y*128+x]-bg)>40 for y in range(30,72) for x in range(58,104)))
    summary.update(decoded=len(levels),marker_transitions=sum(a!=b and min(a,b)>=0 for a,b in zip(levels,levels[1:])),cursor_placed=placed and untouched,cursor_contrast_samples=sorted(a for a,l in zip(arrows,levels) if l>=0)[len([l for l in levels if l>=0])//2:][:1],decode_rc=dec.returncode)
    # Replay the real AUs to the installed viewer in memory, on a one-use loopback URL.
    token='/'+uuid.uuid4().hex; stop=threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):
            if self.path!=token:self.send_error(404);return
            self.send_response(200);self.end_headers()
            try:
                for n,au in enumerate(aus):self.wfile.write(struct.pack('<IQ',len(au),n*3000)+au);time.sleep(.021)
                stop.wait(8)
            except OSError:pass
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
        srv.daemon_threads=True;th=threading.Thread(target=srv.serve_forever);th.start();jf=D/f'viewer-{idx}.json'
        try:
            v=sp.run([str(A/'viewer/ffdec_client.exe'),'--url',f'http://127.0.0.1:{srv.server_port}'+token,'--nopresent','--seconds','5','--json',str(jf)],capture_output=True,timeout=18,creationflags=flags)
            summary['viewer_rc']=v.returncode
            if jf.exists():j=json.loads(jf.read_bytes());summary.update(viewer_decoded=j['decoded'],viewer_mode=j['decode_mode'])
        finally:stop.set();srv.shutdown();th.join()
    return summary

rows=[]
try:
    rects=[]
    for i in range(32):
        r=output_rect(i)
        if not r:break
        rects.append(r)
    for i,r in enumerate(rects):
        try: rows.append(run(i,r))
        except Exception: rows.append({'output':i,'error':traceback.format_exc()[-800:]})
        (D/'result.json').write_text(json.dumps(rows))
finally:(D/'result.json').write_text(json.dumps(rows))
