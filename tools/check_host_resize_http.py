"""Offline host fixture: fake S32 child, real H.264/HTTP. No capture or display calls."""
import http.client, os, struct, subprocess, sys, tempfile, threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from test_host_mode_resize import b, Worker

CHILD = """import sys, struct, time
from pathlib import Path
root=Path(sys.argv[1]); old=not (root/'started').exists(); (root/'started').touch()
au=(root/('1080.h264' if old else '2160.h264')).read_bytes()
sys.stderr.buffer.write(struct.pack('<IQQ',len(au),123 if old else 0,0)+au); sys.stderr.buffer.flush()
if old:
    for _ in range(600):
        if (root/'resize').exists(): break
        time.sleep(.02)
sys.exit(73 if old else 0)
"""

def run():
    ff=os.environ.get('FFMPEG','ffmpeg')
    def ffmpeg(*args, data=None):
        return subprocess.run([ff,'-loglevel','error','-threads','1',*args],input=data,stdout=subprocess.PIPE,check=True).stdout
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
        root=Path(tmp); child=root/'child.py'; child.write_text(CHILD)
        for w,h in ((1920,1080),(3840,2160)):
            filters=f'color=red:size={w}x{h}:rate=1,drawbox=x=iw/2:y=0:w=iw/2:h=ih/2:c=lime:t=fill,drawbox=x=0:y=ih/2:w=iw/2:h=ih/2:c=blue:t=fill,drawbox=x=iw/2:y=ih/2:w=iw/2:h=ih/2:c=white:t=fill'
            ffmpeg('-f','lavfi','-i',filters,'-frames:v','1','-c:v','libx264','-threads','1','-preset','ultrafast','-f','h264',str(root/f'{h}.h264'))
        args=SimpleNamespace(output=0,output_file=str(root/'output'),pointer_file='',cursor_port=0,trial_warm_http=True,seconds=30,warm_daily=False,file='',tee='')
        with patch.multiple(b,a=args,VPL=root,logpath=str(root/'log'),encoder_command=lambda n:[sys.executable,str(child),tmp]):
            worker=Worker(b,0)
            try:
                warm=SimpleNamespace(pool=SimpleNamespace(select=lambda n:worker),request_idr=lambda w:None)
                with patch.object(b,'warm',warm), b.http.server.ThreadingHTTPServer(('127.0.0.1',0),b.H) as srv:
                    th=threading.Thread(target=srv.serve_forever,daemon=True); th.start()
                    conn=http.client.HTTPConnection(*srv.server_address,timeout=12)
                    try:
                        conn.request('GET','/live?n=0'); response=conn.getresponse(); assert response.status==200
                        prev=-1
                        for w,h in ((1920,1080),(3840,2160)):
                            length,pts=struct.unpack('<IQ',response.read(12)); assert pts>prev; prev=pts
                            ppm=ffmpeg('-f','h264','-i','pipe:0','-frames:v','1','-f','image2pipe','-vcodec','ppm','pipe:1',data=response.read(length))
                            magic,wh,maximum,rgb=ppm.split(b'\n',3); assert wh==f'{w} {h}'.encode(), wh
                            samples=[]
                            for y,x in [(h//4,w//4),(h//4,3*w//4),(3*h//4,w//4),(3*h//4,3*w//4)]:
                                off=3*(w*y+x); samples.append(tuple(v>150 for v in rgb[off:off+3]))
                            assert samples==[(1,0,0),(0,1,0),(0,0,1),(1,1,1)],samples
                            print(f'one HTTP response: {w}x{h}, PTS {pts}, four quadrant colors OK')
                            (root/'resize').touch()
                        assert response.read()==b''
                    finally:
                        conn.close(); srv.shutdown(); th.join(2)
            finally: worker.close()
if __name__=='__main__': run()
