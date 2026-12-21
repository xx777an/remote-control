"""Input for one explicitly started viewer on the 1080p virtual extension."""
import sys,time,threading,ctypes,os
from pathlib import Path
P=Path(__file__).resolve().parent
sys.path[:0]=[str(P.parent/'004-desktop'),str(P.parent/'001-webrtc')]
from remote_input import RemoteInput,user32,acceleration,set_acceleration,drag_full_windows,set_drag_full_windows
class Gate:
 def __init__(self):
  self.off=int(os.environ.get('S32_DESK_OFFSET','1920'));self.dev=RemoteInput((1920,1080));self.mu=threading.Lock();self.buttons=set();self.keys=set();self.seq=-1;self.end=self.last=0;self.count=0;self.rel=0;self.saved_accel=None;self.saved_drag=None
 def game(self,on):
  if on and self.saved_accel is None:
   self.saved_accel=acceleration() or (6,10,1);set_acceleration((0,0,0))
  elif not on and self.saved_accel is not None:
   set_acceleration(self.saved_accel);self.saved_accel=None
 def release(self):
  for b in self.buttons:self.dev._button(b,False)
  for k in self.keys:self.dev._key(k,0,0,False)
  self.buttons.clear();self.keys.clear()
 def start(self):
  with self.mu:
   if self.saved_drag is None:
    self.saved_drag=drag_full_windows()
    if self.saved_drag is False:set_drag_full_windows(True)
   self.end=time.monotonic()+float(os.environ.get('S32_INPUT_SECONDS','60'));self.last=time.monotonic()
 def stop(self):
  with self.mu:self.end=0;self.release();self.game(False);self.restore_drag()
 def restore_drag(self):
  if self.saved_drag is not None:
   set_drag_full_windows(self.saved_drag);self.saved_drag=None
 def accept(self,msg):
  with self.mu:
   now=time.monotonic();n,events=msg
   if now>=self.end or n<=self.seq or len(events)>100:return False
   self.seq=n;self.last=now
   for e in events:
    k=e[0];a=e[1:]
    if k=='m':user32.SetCursorPos(self.off+max(0,min(1919,int(a[0]))),max(0,min(1079,int(a[1]))))
    elif k=='r':self.rel+=1;self.game(True);self.dev._rel(a[0],a[1])
    elif k=='g':self.game(bool(a[0]))
    elif k=='b' and a[0] in (1,2,3):self.dev._button(a[0],bool(a[1]));(self.buttons.add if a[1] else self.buttons.discard)(a[0])
    elif k=='w':self.dev._wheel(max(-360,min(360,int(a[0]))))
    elif k=='k' and 1<=a[0]<=254:self.dev._key(a[0],0,0,bool(a[1]));(self.keys.add if a[1] else self.keys.discard)(a[0])
    elif k=='reset':self.release()
    else:continue
    self.count+=1
   return True
 def poll(self):
  with self.mu:
   if time.monotonic()-self.last>1.5:self.release()
