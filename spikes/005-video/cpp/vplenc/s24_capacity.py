"""Compare physical and fast virtual desktop; require pre-disabled MTT device. Run from vplenc."""
from pathlib import Path
import subprocess as s,sys,time,re
sys.path[:0]=['../..','../../../../tools'];import vdd2
from wake_probe import wake_display
out=Path('out/s24-capacity');out.mkdir(exist_ok=True)
def bench(name,idx,pos,seconds):
 a=s.Popen([sys.executable,'../../../../tools/anim_window.py','--pos',pos,'--seconds',str(seconds+5)],stdout=s.DEVNULL)
 try:
  time.sleep(1); p=s.run(['bin/vplenc.exe','--threaded','--unpaced','--output',str(idx),'--seconds',str(seconds),'--out',str(out/(name+'.h264'))],capture_output=True,timeout=seconds+20); t=p.stdout.decode(errors='replace');(out/(name+'.log')).write_text(t);print(t,flush=True);p.check_returncode();return t
 finally:
  if a.poll() is None:a.terminate()
  a.wait()
print(wake_display());bench('physical',0,'200,120',10)
def problem():return int(s.check_output(['powershell','-NoProfile','-Command',"(Get-PnpDeviceProperty -InstanceId 'ROOT\\DISPLAY\\0003' -KeyName DEVPKEY_Device_ProblemCode).Data"]).strip())
assert problem()==22 and not vdd2.find_display()[1]
try:
 assert vdd2._pnp('enable')==0;time.sleep(3); name,active=vdd2.find_display();assert name;assert vdd2.set_mode(name,1920,1080,144,1920,0)==0;time.sleep(2);print('mode',vdd2.current(name));assert vdd2.current(name)==(1920,1080,144,1920,0)
 t=bench('virtual144',1,'2120,120',30);assert 'DXGI rect=1920,0,3840,1080' in t
finally:
 assert vdd2._pnp('disable')==0;time.sleep(2);assert problem()==22 and not vdd2.find_display()[1];print('restored: disabled',flush=True)
f=out/'virtual144.framemd5';s.run(['ffmpeg','-y','-nostdin','-v','error','-xerror','-i',str(out/'virtual144.h264'),'-fps_mode','passthrough','-f','framemd5',str(f)],check=True); hashes=[l.split(',')[-1].strip() for l in f.read_text().splitlines() if not l.startswith('#')];n=int(re.search(r'encoded=(\d+)',t)[1]);print('decoded/distinct',len(hashes),len(set(hashes)));assert len(hashes)==n and len(set(hashes))/30>=60 and float(re.search(r' fps=([\d.]+)',t)[1])>=60 and 'pending=0' in t
