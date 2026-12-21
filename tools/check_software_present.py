"""Draw synthetic H.264 in a private Win32 station, and measure the displayed color."""
from pathlib import Path
import ctypes as c, ctypes.wintypes as w, json, os, sys
from tempfile import TemporaryDirectory
from check_lan_cursor_pixels import private_control, launch, owned_window, wait, bind, u

def main(viewer,clip):
    gd=c.WinDLL('gdi32');getdc=bind(u,'GetDC',w.HDC,w.HWND); release=bind(u,'ReleaseDC',c.c_int,w.HWND,w.HDC)
    pixel=bind(gd,'GetPixel',w.DWORD,w.HDC,c.c_int,c.c_int)
    with TemporaryDirectory(dir=viewer.parent) as t, private_control():
        tmp=Path(t);metrics=tmp/'metrics.json';env=dict(os.environ,RTC_TEST_SOFTWARE_VIDEO='1',LOCALAPPDATA=t);log=tmp/'log.txt'
        with launch(viewer,['--annexb',str(clip),'--seconds','3','--w','320','--h','200','--json',str(metrics)],tmp,env,log) as (pid,done):
            hwnd=wait(lambda:owned_window(pid),'test viewer window')
            readings=set()
            def green():
                dc=getdc(hwnd);mem=bind(gd,'CreateCompatibleDC',w.HDC,w.HDC)(dc)
                bitmap=bind(gd,'CreateCompatibleBitmap',w.HANDLE,w.HDC,c.c_int,c.c_int)(dc,360,260)
                select=bind(gd,'SelectObject',w.HANDLE,w.HDC,w.HANDLE);old=select(mem,bitmap)
                ok=bind(u,'PrintWindow',w.BOOL,w.HWND,w.HDC,w.UINT)(hwnd,mem,1)
                rgb=pixel(mem,160,110) if ok else 0
                select(mem,old);bind(gd,'DeleteObject',w.BOOL,w.HANDLE)(bitmap);bind(gd,'DeleteDC',w.BOOL,w.HDC)(mem);release(hwnd,dc)
                readings.add((bool(ok),rgb))
                return rgb if 100 < ((rgb>>8)&255) and ((rgb>>8)&255)>max(rgb&255,(rgb>>16)&255)+30 else None
            try: color=wait(green,'actual green pixels of the AMD test frame',3)
            except RuntimeError:
                print('readbacks',readings,'viewer status',done(2900),'log',log.read_text(errors='replace')[-2200:],flush=True)
                raise
            assert done(5500)==0
            m=json.loads(metrics.read_text());assert m['presented'] and m['decode_mode']=='software',m
            print('CPU/GDI visible pixel',hex(color),'frames',m['decoded'],'presents',m['presented'])
if __name__=='__main__':main(*[Path(a).resolve() for a in sys.argv[1:]])
