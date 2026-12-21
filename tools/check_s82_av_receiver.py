"""Interactive: read one known marker pixel and timestamp only the owned player."""
import asyncio
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
from types import SimpleNamespace
import time
import subprocess as sp
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import clipboard_session as session
import rtc_audio

U=c.windll.user32; G=c.windll.gdi32
U.FindWindowW.argtypes=[w.LPCWSTR,w.LPCWSTR]; U.FindWindowW.restype=w.HWND
U.FindWindowExW.argtypes=[w.HWND,w.HWND,w.LPCWSTR,w.LPCWSTR]; U.FindWindowExW.restype=w.HWND
U.GetWindowThreadProcessId.argtypes=[w.HWND,c.POINTER(w.DWORD)]
U.GetClientRect.argtypes=[w.HWND,c.POINTER(w.RECT)]
U.ClientToScreen.argtypes=[w.HWND,c.POINTER(w.POINT)]
U.GetDC.argtypes=[w.HWND]; U.GetDC.restype=w.HDC
U.ReleaseDC.argtypes=[w.HWND,w.HDC]
U.WindowFromPoint.argtypes=[w.POINT]; U.WindowFromPoint.restype=w.HWND
U.GetAncestor.argtypes=[w.HWND,w.UINT]; U.GetAncestor.restype=w.HWND
U.GetClassNameW.argtypes=[w.HWND,w.LPWSTR,c.c_int]
U.OpenInputDesktop.argtypes=[w.DWORD,w.BOOL,w.DWORD]; U.OpenInputDesktop.restype=w.HANDLE
U.CloseDesktop.argtypes=[w.HANDLE]
U.GetUserObjectInformationW.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.POINTER(w.DWORD)]
G.GetPixel.argtypes=[w.HDC,c.c_int,c.c_int]; G.GetPixel.restype=w.DWORD

def find_viewer(pid):
    h=None
    while h:=U.FindWindowExW(None,h,'vpldec-s42',None):
        p=w.DWORD(); U.GetWindowThreadProcessId(h,c.byref(p))
        if p.value==pid:
            return h

async def main():
    U.SetProcessDPIAware()
    c.windll.kernel32.SetLastError(0)
    desktop=U.OpenInputDesktop(0,False,1)
    if desktop:
        name=c.create_unicode_buffer(96); needed=w.DWORD()
        ok=U.GetUserObjectInformationW(desktop,2,name,c.sizeof(name),c.byref(needed))
        U.CloseDesktop(desktop)
        print('INPUT_DESKTOP',name.value if ok else 'unreadable',flush=True)
    else:
        print('INPUT_DESKTOP_OPEN_ERROR',c.windll.kernel32.GetLastError(),flush=True)
    root=Path(__file__).resolve().parent
    cfg=SimpleNamespace(**json.loads((root/'session-s81.json').read_text()))
    cfg.mode='connect'
    for n in ('cert','ca','key'):
        setattr(cfg,n,str(root/getattr(cfg,n)))
    player_pid=None
    viewer=None
    real_spawn=rtc_audio.spawn
    real_create=asyncio.create_subprocess_exec
    async def audiostart(*a,**kw):
        nonlocal player_pid
        if a[0]==cfg.audio_player:
            kw['stderr']=None
            driver=os.environ.get('RTC_TEST_SDL')
            if driver and driver != 'lowbuf':
                kw['env']=dict(os.environ,SDL_AUDIODRIVER=driver)
            if driver == 'lowbuf':
                a=(a[0],'-fflags','nobuffer','-flags','low_delay','-max_delay','0',*a[1:])
        p=await real_spawn(*a,**kw)
        if a[0]==cfg.audio_player:
            player_pid=p.pid
        return p
    async def start(*a,**kw):
        nonlocal viewer
        p=await real_create(*a,**kw)
        if 'rtc_s82_probe.exe' in a[0]:
            viewer=p
        return p
    rtc_audio.spawn=audiostart
    asyncio.create_subprocess_exec=start
    args=SimpleNamespace(mode='view',viewer=['C:/rtc/rtc_s82_probe.exe','--udp','192.168.6.2:8861','--control','192.168.6.2:8860','--x','80','--y','70','--w','720','--h','480','--seconds','30'])
    job=asyncio.create_task(session.run(cfg,args))
    meter=None
    try:
        stop=time.monotonic()+8
        h=None
        while time.monotonic()<stop:
            h=find_viewer(viewer.pid) if viewer else None
            if h and player_pid:
                break
            await asyncio.sleep(.05)
        assert h and player_pid, 'viewer or authenticated player missing'
        meter=await real_create(str(root/'s82_av_meter.exe'),'--measure-pid',str(player_pid),'22000',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,creationflags=sp.CREATE_NO_WINDOW)
        (root/'s82-av.ready').write_text(str(viewer.pid))
        dc=U.GetDC(None); assert dc
        video=[]; previous=False; visible=0; samples=0; hits={}; colors={}
        try:
            end=time.monotonic()+21
            while time.monotonic()<end and not job.done():
                r=w.RECT(); U.GetClientRect(h,c.byref(r))
                pt=w.POINT(r.right//2,r.bottom//2); U.ClientToScreen(h,c.byref(pt))
                samples+=1
                hit=U.WindowFromPoint(pt)
                root_hit=U.GetAncestor(hit,2) or hit
                cls=c.create_unicode_buffer(96)
                if root_hit:
                    U.GetClassNameW(root_hit,cls,len(cls))
                name=cls.value or 'none'
                hits[name]=hits.get(name,0)+1
                if root_hit==h:
                    visible+=1
                    px=G.GetPixel(dc,pt.x,pt.y)
                    colors[px]=colors.get(px,0)+1
                    red,green,blue=px&255,(px>>8)&255,(px>>16)&255
                    mark=red>190 and green<75 and blue>190
                    if mark and not previous:
                        video.append(time.perf_counter_ns()//100)
                    previous=mark
                await asyncio.sleep(.004)
        finally:
            U.ReleaseDC(None,dc)
        out,err=await asyncio.wait_for(meter.communicate(),6)
        assert meter.returncode==0,(meter.returncode,err)
        print('AV_RESULT',json.dumps(dict(video=video,audio=list(map(int,out.split())),visible=visible,samples=samples,viewer=h,hits=hits,colors=sorted(colors.items(),key=lambda v:-v[1])[:6])),flush=True)
    finally:
        await rtc_audio.stop(meter)
        job.cancel()
        await asyncio.gather(job,return_exceptions=True)

if __name__=='__main__':
    asyncio.run(main())
