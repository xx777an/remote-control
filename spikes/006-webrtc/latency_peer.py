"""Short read-only LAN video benchmark. SSH carries only HTTP signaling and stats."""
from minimal import P, EDGE
import http.server,json,threading,time,secrets,tempfile,subprocess as sp, pathlib,base64,sys
key='/'+secrets.token_hex(16)+'/'; data={}; tag='s32-'+secrets.token_hex(5); remote='C:/Users/Administrator/AppData/Local/hermes/cache/scratch/'+tag
from hands_input import Gate
gate=Gate()
import os
probe=os.getenv("S32_VIEW_PREFLIGHT")=="1"
native=True
vpl=P.parent/'005-video/cpp/vplenc'
class H(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  k=self.path.removeprefix(key)
  if probe and self.path==key+'wait':
   data['ready']=True;self.send_response(302);self.send_header('Location',key+'#receive');self.end_headers();return
  if self.path==key+'wait':
   (P/'hands-ready.txt').write_text(tag+' '+str(time.time()))
   self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(("<title>xj-f 远程桌面</title><body style='background:#153d67;color:white;font:36px sans-serif;text-align:center;padding-top:15vh'>xj-f 远程桌面<p><button style='font-size:40px' onclick=\"this.disabled=true;fetch('ready',{method:'POST',body:'true'}).then(()=>location.replace('./#receive'))\">开始控制</button>").encode());return
  if self.path==key+'clock':
   self.send_response(200);self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(str(time.perf_counter()*1000).encode());return
  if native and self.path==key+'live' and not data.get('started'):
   gate.start();data['started']=True;self.send_response(200);self.send_header('Content-Type','application/octet-stream');self.end_headers()
   with (P/'hands-encoder.log').open('w') as log, sp.Popen([sys.executable,str(P/'latency_target.py')],stdin=sp.PIPE,stdout=sp.DEVNULL) as anim:
    data['fixturePid']=anim.pid;data['fixturePipe']=anim.stdin
    try:
     with sp.Popen([str(vpl/'bin/vplenc.exe'),'--threaded','--unpaced','--output','1','--seconds',('18' if probe else '60'),'--kbps','12000','--out','s32:pipe'],cwd=vpl,stdout=log,stderr=sp.PIPE) as enc:
      try:
       while block:=enc.stderr.read1(65536):self.wfile.write(block)
      finally:
       enc.stderr.close()
    finally:
     if anim.poll() is None:anim.terminate()
   return
  if not self.path.startswith(key) or (k and k not in ('offer','answer')) or (k and k not in data):return self.send_error(404)
  b=json.dumps(data[k]).encode() if k else (P/('latency.html' if native else 'lan.html')).read_bytes();self.send_response(200);self.send_header('Cache-Control','no-store');self.send_header('Content-Type','application/json' if k else 'text/html');self.end_headers();self.wfile.write(b)
 def do_POST(self):
  k=self.path.removeprefix(key)
  if self.path==key+'pulse' and probe and data.get('fixturePid') and self.headers.get('Origin')==f'http://127.0.0.1:{self.server.server_port}':
   import ctypes as c
   u=c.windll.user32;h=u.FindWindowW(None,'Latency probe '+str(data['fixturePid']));pid=c.c_ulong();u.GetWindowThreadProcessId(h,c.byref(pid));child=u.FindWindowExW(h,0,None,None) or h
   if data['fixturePipe'].closed:return self.send_error(409) # dedicated child stdin only; no OS input
   data['fixturePipe'].write(b'p');data['fixturePipe'].flush()
   self.send_response(204);self.end_headers();return
  if self.path==key+'input':
   if probe or self.headers.get('Origin')!=f'http://127.0.0.1:{self.server.server_port}' or int(self.headers.get('Content-Length',0))>4096:return self.send_error(403)
   ok=gate.accept(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send_response(204 if ok else 403);self.end_headers();return
  if not self.path.startswith(key) or k not in ('offer','answer','tx','rx','rxProgress','ready'):return self.send_error(404)
  data[k]=json.loads(self.rfile.read(min(400000,int(self.headers['Content-Length']))));self.send_response(204);self.end_headers()
ssh=['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ExitOnForwardFailure=yes','-i',str(pathlib.Path.home()/'.ssh/id_ed25519_147')];target='Administrator@192.168.6.3'
with http.server.ThreadingHTTPServer(('127.0.0.1',0),H) as srv,tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
 port=srv.server_port;url=f'http://127.0.0.1:{port}{key}';threading.Thread(target=srv.serve_forever,daemon=True).start();ps=[]
 try:
  def launch(cmd):ps.append(sp.Popen(cmd,stdout=sp.DEVNULL,stderr=sp.DEVNULL))
  launch(ssh+['-N','-R',f'127.0.0.1:{port}:127.0.0.1:{port}',target]);time.sleep(1);assert ps[0].poll() is None
  def remoteps(script):return sp.check_output(ssh+[target,'powershell -NoProfile -EncodedCommand '+base64.b64encode(script.encode('utf-16le')).decode()],timeout=20)
  remoteps(f"$ErrorActionPreference='Stop';$a=New-ScheduledTaskAction -Execute '{EDGE}' -Argument '--no-first-run --no-default-browser-check --autoplay-policy=no-user-gesture-required --user-data-dir={remote} --disable-background-timer-throttling --disable-renderer-backgrounding --disable-features=msEdgeFirstRunExperience --start-maximized --app={url}wait';$pr=New-ScheduledTaskPrincipal -UserId Administrator -LogonType Interactive;Register-ScheduledTask -TaskName {tag} -Action $a -Principal $pr | Out-Null;Start-ScheduledTask -TaskName {tag}")
  for _ in range(1200):
   if data.get('ready'):break
   time.sleep(.1)
  else:raise TimeoutError('147 did not click Start; no video sent')
  launch([EDGE,'--headless=new','--disable-user-media-security','--auto-select-desktop-capture-source=Entire screen','--auto-select-screen-capture-source','--enable-usermedia-screen-capturing','--autoplay-policy=no-user-gesture-required','--no-first-run','--user-data-dir='+prof,url+('#canvas' if '--canvas' in sys.argv else ('#send60' if '--exact' in sys.argv else '#send'))]);
  for i in range(75):
   if probe and i>=23:break
   gate.poll()
   if 'tx' in data and 'rx' in data:break
   time.sleep(1)
  result={k:data.get(k,data.get('rxProgress','timeout') if k=='rx' else 'timeout') for k in ('tx','rx')};result['transport_cc']='transport-cc' in data.get('answer',{}).get('sdp','');(P/('latency-result.json' if probe else 'hands-result.json' if native else 'lan-canvas.json' if '--canvas' in sys.argv else ('lan-exact.json' if '--exact' in sys.argv else 'lan-screen.json'))).write_text(json.dumps(result,indent=2));print({k:(v[-1] if isinstance(v,list) else v) for k,v in result.items()})
 finally:
  gate.stop();print("INPUT_COUNT",gate.count,flush=True)
  script=f"Unregister-ScheduledTask -TaskName {tag} -Confirm:$false -ErrorAction SilentlyContinue;$p='{remote}';Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\"|Where-Object {{$_.CommandLine -like ('*'+$p+'*')}}|ForEach-Object {{Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue}};Start-Sleep -Milliseconds 700;if(Test-Path $p){{Remove-Item -LiteralPath $p -Recurse -Force}};if(Test-Path $p){{exit 1}}";sp.run(ssh+[target,'powershell -NoProfile -EncodedCommand '+base64.b64encode(script.encode('utf-16le')).decode()],timeout=20,check=True)
  for p in reversed(ps):
   if p.poll() is None:p.terminate()
   p.wait(10)
  srv.shutdown()
