"""Bounded H.264 compatibility encoder. Called only by a lease-owned capture worker."""
import re
import subprocess
import time
from pathlib import Path

_AUD = re.compile(rb'\x00\x00(?:\x00)?\x01\x09')
_IDR = re.compile(rb'\x00\x00\x01[\x05\x25\x45\x65]')
MAX_AU = 8 << 20

def is_idr(au): return bool(_IDR.search(au))

def units(pipe, block=65536):
    pending = bytearray(); first = False; pos = 0
    read = getattr(pipe, 'read1', pipe.read)
    while True:
        chunk = read(block)
        if not chunk: break
        pending.extend(chunk)
        while (match := _AUD.search(pending, pos)):
            if first:
                if match.start() > MAX_AU: raise ValueError('oversized access unit')
                yield bytes(pending[:match.start()]); del pending[:match.start()]; pos = match.end()-match.start()
            else:
                first = True; pos = match.end()
        pos = max(pos, len(pending)-4)
        if len(pending) > MAX_AU: raise ValueError('oversized access unit')
    if first and pending: yield bytes(pending)

def desktop(rect, fps):
    if not rect or len(rect)!=4 or not all(isinstance(x,int) for x in rect): raise ValueError('no selected display')
    x,y,w,h=rect
    if not (16<=w<=8192 and 16<=h<=8192): raise ValueError('invalid display size')
    return ['-f','gdigrab','-draw_mouse','0','-framerate',str(fps),'-offset_x',str(x),'-offset_y',str(y),'-video_size',f'{w}x{h}','-i','desktop']

def command(ff, codec, source, fps, kbps, duration):
    opts={'h264_amf':['-usage','ultralowlatency'], 'h264_nvenc':['-preset','p3','-tune','ull'], 'h264_qsv':['-async_depth','1'], 'libx264':['-preset','ultrafast','-tune','zerolatency','-threads','4']}[codec]
    return [str(ff),'-nostdin','-hide_banner','-loglevel','error',*source,'-t',str(duration),'-an','-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','nv12' if codec!='libx264' else 'yuv420p','-c:v',codec,*opts,'-bf','0','-g',str(fps),'-b:v',f'{kbps}k','-bsf:v','h264_metadata=aud=insert','-flush_packets','1','-f','h264','pipe:1']

def run(worker, backend, output, offset, deadline, log):
    from input_server import output_rect
    ff = Path(backend.a.encoder).resolve().parent.parent / 'features/ffmpeg.exe'
    if not ff.is_file(): return False
    rect = output_rect(output)
    if not rect: return False
    for codec in ('h264_amf','h264_nvenc','h264_qsv','libx264'):
        fps = min(backend.a.fps, 24 if codec=='libx264' else 60)
        source = desktop(rect,fps); left=deadline-time.monotonic()
        if left<=0 or worker._closing.is_set(): return False
        # A hung driver must not consume the entire first-frame window.
        import threading
        with worker._process_lock:
            if worker._closing.is_set(): return False
            child=subprocess.Popen(command(ff,codec,source,fps,backend.a.kbps,left),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            worker.process=child
        seen=0; check=0.; started=time.monotonic()
        def expire():
            if child.poll() is None: child.kill()
        timer=threading.Timer(1.6,expire);timer.start()
        try:
            for au in units(child.stdout):
                now=time.monotonic()
                if worker._closing.is_set(): return False
                if now>=check:
                    if output_rect(output)!=rect: return False
                    check=now+0.5
                if not seen:
                    if not is_idr(au): continue
                    timer.cancel(); print(f'video output={output}: {codec} first IDR, {now-started:.3f}s',flush=True)
                worker.feed.push(offset+seen*90000//fps,au);seen+=1
        finally:
            timer.cancel();timer.join();expire();child.wait();child.stdout.close()
        if seen: offset+=(seen+1)*90000//fps
        if time.monotonic()>=deadline-.25: return bool(seen)
    return False
