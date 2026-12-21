"""Interactive desktop DDA acceptance. Never writes or exports desktop pixels."""
import ast, ctypes as c, ctypes.wintypes as w, hashlib, http.server, json, os, re, struct, subprocess as sp, sys, threading, time, traceback, uuid
from pathlib import Path
from types import SimpleNamespace
A=Path(r'C:\rtc-numeric\RemoteClientLanTrial'); D=Path(sys.argv[1]); sys.path.insert(0,str(A/'engine/tools'))
from input_server import output_rect
U=c.windll.user32; G=c.windll.gdi32
U.SetProcessDpiAwarenessContext(c.c_void_p(-4)); U.CreateWindowExW.restype=w.HWND; U.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID]; U.GetDC.argtypes=[w.HWND];U.GetDC.restype=w.HDC;U.FillRect.argtypes=[w.HDC,c.POINTER(w.RECT),w.HBRUSH];G.CreateSolidBrush.restype=w.HBRUSH;G.DeleteObject.argtypes=[w.HANDLE];U.ReleaseDC.argtypes=[w.HWND,w.HDC];U.DestroyWindow.argtypes=[w.HWND]
flags=sp.CREATE_NO_WINDOW
src=ast.parse((A/'engine/tools/native_stream.py').read_bytes());fn=next(n for n in src.body if isinstance(n,ast.FunctionDef) and n.name=='encoder_command'); ns={'a':SimpleNamespace(encoder=A/'viewer/vplenc-combined.exe',seconds=4,kbps=8000,fps=144)};exec(compile(ast.Module([fn],[]),'installed','exec'),ns)

def test():
 r=output_rect(0); assert r; x,y,width,height=r; ox,oy=96,96
 win=U.CreateWindowExW(0x08000088,'STATIC','120 Hz numbered frames',0x80000000,x+ox,y+oy,128,48,None,None,None,None); assert win
 U.ShowWindow(w.HWND(win),8);U.UpdateWindow(w.HWND(win)); dc=U.GetDC(win); assert dc
 header=struct.pack('<IiiHHIIiiII',40,16,-2,1,32,0,128,0,0,0,0); G.StretchDIBits.argtypes=[w.HDC]+[c.c_int]*8+[c.c_void_p,c.c_void_p,w.UINT,w.DWORD]
 def paint(n):
  bits=[1,0]+[(n>>i)&1 for i in range(12)]+[0,1];b=b''.join(bytes([95+65*v])*3+bytes([0]) for v in bits+[1-i for i in bits]);assert G.StretchDIBits(dc,0,0,128,48,0,0,16,2,b,header,0,0x00CC0020)>0;G.GdiFlush()
 cmd=ns['encoder_command'](0); assert '--capture' in cmd and cmd[cmd.index('--capture')+1]=='dxgi';f=D/'off';f.write_text('0');cmd+=['--pointer-file',str(f)];stamps={};parts=[];paint(0);p=None
 try:
  p=sp.Popen(cmd,stdout=sp.PIPE,stderr=sp.PIPE,creationflags=flags)
  if "--coarse-timer" in sys.argv:
   power=(w.DWORD*3)(1,4,4);ker=c.windll.kernel32;ker.SetProcessInformation.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];assert ker.SetProcessInformation(w.HANDLE(int(p._handle)),4,c.byref(power),c.sizeof(power))
  t=threading.Thread(target=lambda:parts.append(p.communicate()));t.start();now=time.perf_counter;start=now();last=-1
  while t.is_alive() and now()-start<9:
   n=int((now()-start)*120)
   if n!=last:paint(n);stamps[n]=now();last=n
   time.sleep(.0005)
 finally:
  if p and p.poll() is None:p.kill()
  if p:t.join(5)
  U.ReleaseDC(win,dc);U.DestroyWindow(win)
 log,wire=parts[0];aus=[];i=0
 while i+12<=len(wire):
  size,pts=struct.unpack_from('<IQ',wire,i);i+=12
  if not 0<size<=8<<20 or i+size>len(wire):break
  aus.append(wire[i:i+size]);i+=size
 res={'rc':p.returncode,'size':[width,height],'encoded':len(aus),'source_calls_per_s':round((len(stamps)-1)/(max(stamps.values())-min(stamps.values())),2),'log':[s for s in log.decode('utf8','replace').splitlines() if any(k in s for k in ['capture source','DXGI rect','encoder:','WGC','failed','FATAL','compositor boost'])][-8:]}
 if not aus:return res
 rr=sp.run([str(A/'features/ffmpeg.exe'),'-v','error','-threads','2','-f','h264','-i','pipe:0','-vf',f'crop=128:48:{ox}:{oy},format=gray','-vsync','0','-f','rawvideo','pipe:1'],input=b''.join(aus),capture_output=True,timeout=20,creationflags=flags);assert rr.returncode==0
 out=rr.stdout;ids=[];sz=128*48;res['decoded']=len(out)//sz
 for j in range(0,len(out)-sz+1,sz):
  line=lambda yy:[out[j+yy*128+4+8*k]>127 for k in range(16)];b=line(10);inv=line(36)
  if b[:2]!=[1,0] or b[14:]!=[0,1] or any(i==k for i,k in zip(b,inv)):continue
  n=sum(int(b[k+2])<<k for k in range(12));
  if n in stamps:ids.append(n)
 res['valid']=len(ids);res['unique']=len(set(ids));res['in_order']=ids==sorted(ids)
 if len(set(ids))>1:res['span_s']=round(stamps[max(ids)]-stamps[min(ids)],3);res['unique_fps']=round((len(set(ids))-1)/(stamps[max(ids)]-stamps[min(ids)]),2)
 res['pass']=bool(res.get('in_order') and res.get('unique_fps',0)>100 and any('compositor boost acquired' in l for l in res['log']) and any('compositor boost released' in l for l in res['log']));return res

try:res=test()
except Exception:res={'error':traceback.format_exc()[-600:]}
(D/'result.json').write_text(json.dumps(res))
