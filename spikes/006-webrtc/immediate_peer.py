"""Short read-only LAN video benchmark. SSH carries only HTTP signaling and stats."""
from minimal import P, EDGE
import http.server,json,threading,time,secrets,tempfile,subprocess as sp, pathlib,base64,sys
key='/'+secrets.token_hex(16)+'/'; data={}; tag='s32-'+secrets.token_hex(5); remote='C:/Users/Administrator/AppData/Local/hermes/cache/scratch/'+tag
from hands_input import Gate
from abctl import ABR
from drag_visual import live_drag
from contextlib import nullcontext
gate=Gate()
import os
probe=os.getenv("S32_VIEW_PREFLIGHT")=="1"
game=os.getenv('S32_GAME')=='1'
seconds=os.environ.get('S32_SECONDS','60')
motion=probe and os.getenv("S32_MOTION")=="1"
native=True
jpath=os.getenv('S32_JSONL')
def jlog(k,v):
 if jpath:
  with open(jpath,'a') as fh:fh.write(json.dumps({'t':round(time.time(),3),'k':k,'v':v})+'\n')
vpl=P.parent/'005-video/cpp/vplenc'
class H(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def log(self):
  f=os.getenv('S32_ACCESS_LOG')
  if f:
   with open(f,'a') as fh:fh.write(self.command+' '+self.path.removeprefix(key)+'\n')
 def do_GET(self):
  self.log()
  k=self.path.split('?')[0].removeprefix(key)
  if self.path==key+'ready':
   data['ready']=True;self.send_response(302);self.send_header('Location',key+('#game' if game else ''));self.end_headers();return
  if (probe or os.getenv('S32_AUTO_START')=='1') and self.path==key+'wait':
   data['ready']=True;self.send_response(302);self.send_header('Location',key+('#game' if game else '?motion=1' if motion else '?probe=1'));self.end_headers();return
  if self.path==key+'wait':
   (P/'hands-ready.txt').write_text(tag+' '+str(time.time()))
   self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(("<title>xj-f 远程桌面</title><body style='background:#153d67;color:white;font:36px sans-serif;text-align:center;padding-top:15vh'>xj-f 远程桌面<p><a href='ready' style='font-size:40px;display:inline-block;padding:12px 32px;background:#fff;color:#153d67;text-decoration:none;border-radius:6px'>开始控制</a>").encode());return
  if self.path==key+'input_client.js':
   self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write((P/'input_client.js').read_bytes());return
  if self.path==key+'clock':
   self.send_response(200);self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(str(time.perf_counter()*1000).encode());return
  if native and self.path==key+'live' and not data.get('started'):
   gate.start();data['started']=True;self.send_response(200);self.send_header('Content-Type','application/octet-stream');self.end_headers()
   start_kbps=int(os.environ.get('S32_KBPS','8000'));kbpath=P/'kbps.txt'
   abl=ABR(kbpath,start_kbps,floor=max(1500,start_kbps//4),ceil=int(os.environ.get('S32_KBPS_CEIL',max(start_kbps,25000))))
   data['abr']=abl
   logname='game-encoder.log' if game else 'motion-encoder.log' if motion else 'probe-encoder.log' if probe else 'hands-encoder.log'
   with (nullcontext() if (probe or game) else live_drag()), (P/logname).open('w') as log, (nullcontext(None) if (game or os.getenv('S32_NO_FIXTURE')=='1') else sp.Popen([sys.executable,str(P/('number_target.py' if probe else 'hands_note.py'))],stdin=sp.PIPE,stdout=sp.DEVNULL)) as anim:
    if anim:data['fixturePid']=anim.pid;data['fixturePipe']=anim.stdin
    try:
     with sp.Popen([str(vpl/'bin/vplenc.exe'),'--threaded','--unpaced','--output',('0' if game else '1'),'--seconds',(os.environ.get('S32_PROBE_SECONDS','18') if probe else seconds),'--kbps',str(start_kbps),'--kbps-file',str(kbpath),'--fps',os.environ.get('S32_FPS','144')]+(['--bufkb',os.environ['S32_BUFKB']] if os.environ.get('S32_BUFKB') else [])+['--async',os.environ.get('S32_ASYNC_DEPTH','4'),'--out','s32:pipe'],cwd=vpl,stdout=log,stderr=sp.PIPE) as enc:
      try:
       tick_at=time.perf_counter()
       while block:=enc.stderr.read1(65536):
        w0=time.perf_counter();self.wfile.write(block)
        abl.report_write((time.perf_counter()-w0)*1000.0,len(block))
        if time.perf_counter()-tick_at>=0.4:
         tick_at=time.perf_counter();abl.tick()
         jlog('abr',{'kbps':abl.kbps,'ewma':round(abl.ewma,2),'mbps':round(abl.mbps(),3),'bytes':abl.bytes})
      finally:
       enc.stderr.close();data['live_done']=True
      print('ABR start=%d end=%d avg=%.2fMbps ewma=%.1fms changes=%s'%(start_kbps,abl.kbps,abl.mbps(),abl.ewma,abl.changes),flush=True)
    finally:
     if anim and anim.poll() is None:anim.terminate()
   return
  if not self.path.startswith(key) or (k and k not in ('offer','answer')) or (k and k not in data):return self.send_error(404)
  b=json.dumps(data[k]).encode() if k else (P/('immediate.html' if native else 'lan.html')).read_bytes();self.send_response(200);self.send_header('Cache-Control','no-store');self.send_header('Content-Type','application/json' if k else 'text/html');self.end_headers();self.wfile.write(b)
 def do_POST(self):
  self.log()
  k=self.path.split('?')[0].removeprefix(key)
  if self.path==key+'bye':data['live_done']=True;self.send_response(204);self.end_headers();return
  if self.path==key+'pulse' and probe and data.get('fixturePid') and self.headers.get('Origin')==f'http://127.0.0.1:{self.server.server_port}':
   import ctypes as c
   u=c.windll.user32;h=u.FindWindowW(None,'Latency probe '+str(data['fixturePid']));pid=c.c_ulong();u.GetWindowThreadProcessId(h,c.byref(pid));child=u.FindWindowExW(h,0,None,None) or h
   if data['fixturePipe'].closed:return self.send_error(409) # dedicated child stdin only; no OS input
   n=int(self.rfile.read(min(4,int(self.headers.get('Content-Length',0)))));assert 1<=n<=30;data['fixturePipe'].write(bytes([n]));data['fixturePipe'].flush()
   self.send_response(204);self.end_headers();return
  if motion and self.path==key+'input' and self.headers.get('Origin')==f'http://127.0.0.1:{self.server.server_port}' and int(self.headers.get('Content-Length',0))<=4096:
   seq,ev=json.loads(self.rfile.read(int(self.headers['Content-Length'])));assert len(ev)==1 and ev[0][0]=='m';n=ev[0][1];assert 1<=n<=250;data['fixturePipe'].write(bytes([n]));data['fixturePipe'].flush();self.send_response(204);self.end_headers();return
  if self.path==key+'input':
   if probe or self.headers.get('Origin')!=f'http://127.0.0.1:{self.server.server_port}' or int(self.headers.get('Content-Length',0))>4096:return self.send_error(403)
   ok=gate.accept(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(204 if ok else 403);self.end_headers();return
  if not self.path.startswith(key) or k not in ('offer','answer','tx','rx','rxProgress','ready','grab'):return self.send_error(404)
  n=int(self.headers.get('Content-Length','0'));limit=24*1024*1024 if k=='grab' else 4*1024*1024 if k in ('rx','tx') else 400000
  if not 0<n<=limit:return self.send_error(413)
  raw=self.rfile.read(n)
  try:data[k]=json.loads(raw)
  except Exception:
   return self.send_error(400)
  if k in ('rxProgress','rx','tx','answer'):
   jlog(k,data[k])
   if k=='rxProgress':data['nposts']=data.get('nposts',0)+1
  if k=='grab':
   import base64 as _b
   try:
    (P/'client_frame.png').write_bytes(_b.b64decode(data[k]['png'].split('base64,',1)[1]))
   except Exception as e:print('grab decode failed:',e,flush=True)
  self.send_response(204);self.end_headers()
peer=os.environ.get('S32_PEER','147'); target,identity={'147':('Administrator@192.168.6.3','id_ed25519_147'),'ai9h365-880m':('Administrator@ai9h365-880m','id_ed25519_remote'),'127kf':('Administrator@192.168.1.6','id_ed25519_remote')}[peer]
ssh=['ssh','-T','-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ExitOnForwardFailure=yes','-i',str(pathlib.Path.home()/'.ssh'/identity)]
with http.server.ThreadingHTTPServer(('127.0.0.1',0),H) as srv,tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
 port=srv.server_port;url=f'http://127.0.0.1:{port}{key}';print('URL',url,flush=True);threading.Thread(target=srv.serve_forever,daemon=True).start();ps=[]
 try:
  def launch(cmd):ps.append(sp.Popen(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL))
  hl='--headless=new ' if os.getenv('S32_HEADLESS')=='1' else ''
  launch(ssh+['-N','-R',f'127.0.0.1:{port}:127.0.0.1:{port}',target]);time.sleep(1);assert ps[0].poll() is None
  def remoteps(script):return sp.check_output(ssh+[target,'powershell -NoProfile -EncodedCommand '+base64.b64encode(script.encode('utf-16le')).decode()],timeout=20)
  mode_url=('?grab=1' if os.getenv('S32_GRAB')=='1' else '?probe=1&n=%s&gap=%s&dur=%s'%(os.environ.get('S32_PROBE_N','30'),os.environ.get('S32_PROBE_GAP','230'),os.environ.get('S32_PAGE_DUR','70')) if probe else '?dur=%s'%os.environ.get('S32_PAGE_DUR','70') if os.getenv('S32_AUTO_START')=='1' else '?motion=1' if motion else '?game=1' if game else 'wait')
  remoteps(f"$ErrorActionPreference='Stop';$a=New-ScheduledTaskAction -Execute '{EDGE}' -Argument '{hl}--no-first-run --no-default-browser-check --autoplay-policy=no-user-gesture-required --user-data-dir={remote} --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows --disable-features=msEdgeFirstRunExperience,WebRtcHideLocalIpsWithMdns,CalculateNativeWinOcclusion,IntensiveWakeUpThrottling --start-maximized --app={url}{mode_url}';$pr=New-ScheduledTaskPrincipal -UserId Administrator -LogonType Interactive;Register-ScheduledTask -TaskName {tag} -Action $a -Principal $pr -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries) | Out-Null;Start-ScheduledTask -TaskName {tag}")
  if probe or motion or game or os.getenv('S32_GRAB')=='1':data['ready']=True  # page opened directly at ?probe=1, no landing page handshake
  for _ in range(6000):
   if data.get('ready'):break
   time.sleep(.1)
  else:raise TimeoutError(f'{peer}: Start not received; no video sent')
  launch([EDGE,'--headless=new','--disable-user-media-security','--auto-select-desktop-capture-source=Entire screen','--auto-select-screen-capture-source','--enable-usermedia-screen-capturing','--disable-features=WebRtcHideLocalIpsWithMdns','--autoplay-policy=no-user-gesture-required','--no-first-run','--user-data-dir='+prof,url+'?dur=%s'%os.environ.get('S32_PAGE_DUR','70')+('#canvas' if '--canvas' in sys.argv else ('#send60' if '--exact' in sys.argv else '#send'))]);
  for i in range(75):
   if probe and ('rx' in data or i>=45):break
   gate.poll()
   if 'tx' in data and 'rx' in data:break
   time.sleep(1)
  def dump():
   r={k:data.get(k,data.get('rxProgress','timeout') if k=='rx' else 'timeout') for k in ('tx','rx')};r['transport_cc']='transport-cc' in data.get('answer',{}).get('sdp','')
   (P/('game-result.json' if game else 'motion-result.json' if motion else 'immediate-result.json' if probe else 'hands-result.json' if native else 'lan-canvas.json' if '--canvas' in sys.argv else ('lan-exact.json' if '--exact' in sys.argv else 'lan-screen.json'))).write_text(json.dumps(r,indent=2))
   return r
  result=dump();print({k:(v[-1] if isinstance(v,list) else v) for k,v in result.items()})
  hold=int(os.environ.get('S32_HOLD','0'))
  if hold:
   t_end=time.time()+hold
   last_dump=time.time()
   while time.time()<t_end and not data.get('live_done'):
    time.sleep(1)
    if time.time()-last_dump>=15:
     last_dump=time.time();dump();print('t=%ds posts=%s frames=%s' % (time.time()-t_end+hold, data.get('nposts'), (data.get('rxProgress') or {}).get('frames')), flush=True)
   fin=dump()['rx'];print('HOLD_FINAL frames=',fin.get('frames') if isinstance(fin,dict) else fin,flush=True)
 finally:
  gate.stop();print("INPUT_COUNT",gate.count,flush=True)
  script=f"Unregister-ScheduledTask -TaskName {tag} -Confirm:$false -ErrorAction SilentlyContinue;$p='{remote}';Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\"|Where-Object {{$_.CommandLine -like ('*'+$p+'*')}}|ForEach-Object {{Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue}};Start-Sleep -Milliseconds 700;if(Test-Path $p){{Remove-Item -LiteralPath $p -Recurse -Force}};if(Test-Path $p){{exit 1}}";sp.run(ssh+[target,'powershell -NoProfile -EncodedCommand '+base64.b64encode(script.encode('utf-16le')).decode()],timeout=20,check=True)
  for p in reversed(ps):
   if p.poll() is None:p.terminate()
   p.wait(10)
  srv.shutdown()
