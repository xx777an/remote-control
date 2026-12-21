from pathlib import Path
import subprocess as s,sys,time,os,json
p=Path(__file__).resolve().parent;sys.path[:0]=[str(p.parents[1]/'tools'),str(p.parent/'005-video')];import vdd2
from wake_probe import wake_display
def problem():return int(s.check_output(['powershell','-NoProfile','-Command',"(Get-PnpDeviceProperty -InstanceId 'ROOT\\DISPLAY\\0003' -KeyName DEVPKEY_Device_ProblemCode).Data"]).strip())
assert problem()==22 and not vdd2.find_display()[1];wake_display()
try:
 assert vdd2._pnp('enable')==0;time.sleep(3);n,active=vdd2.find_display();assert n and vdd2.set_mode(n,1920,1080,144,1920,0)==0;time.sleep(2);assert vdd2.current(n)==(1920,1080,144,1920,0)
 s.run([sys.executable,str(p/'hands_peer.py')],env=dict(os.environ,S32_IDLE_KEEPALIVE='1',S32_HALF_REFRESH='1',S32_TIMING='1'),stdout=s.DEVNULL,stderr=s.PIPE,check=True,timeout=215)
finally:
 assert vdd2._pnp('disable')==0;time.sleep(2);assert problem()==22 and not vdd2.find_display()[1];print('VDD restored')
