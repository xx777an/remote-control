"""A live stream beginning with one complete IDR must not wait for a second IDR."""
import io
import json
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from codec_fallback import units, is_idr


def check(viewer, ffmpeg):
    stream = subprocess.check_output([ffmpeg, '-loglevel', 'error', '-f', 'lavfi', '-i',
        'testsrc2=size=320x180:rate=15', '-frames:v', '24', '-c:v', 'libx264',
        '-tune', 'zerolatency', '-g', '150', '-bf', '0', '-x264-params', 'aud=1:scenecut=0',
        '-f', 'h264', 'pipe:1'], timeout=10)
    frames = list(units(io.BytesIO(stream)))
    assert len(frames) == 24 and [i for i, au in enumerate(frames) if is_idr(au)] == [0]
    stop = threading.Event()
    class Stream(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            self.send_response(200); self.end_headers()
            if not self.path.startswith('/live'): return
            for i, au in enumerate(frames):
                self.wfile.write(struct.pack('<IQ',len(au),i*6000)+au); self.wfile.flush()
                if stop.wait(.065): return
            stop.wait(4)
    with ThreadingHTTPServer(('127.0.0.1', 0), Stream) as server, tempfile.TemporaryDirectory() as tmp:
        t = threading.Thread(target=server.serve_forever); t.start()
        try:
            result = Path(tmp)/'result.json'
            p = subprocess.run([viewer, '--url', f'http://127.0.0.1:{server.server_port}/live',
                '--nopresent', '--seconds', '3', '--json', str(result)], capture_output=True, timeout=12)
            assert p.returncode == 0, p.stdout[-1000:]
            n=json.loads(result.read_bytes())['decoded']
            print(f'single-IDR live stream: decoded {n}/{len(frames)}', flush=True)
            assert n == len(frames), 'viewer lost the reference chain immediately after the first IDR'
        finally:
            stop.set(); server.shutdown(); t.join()

if __name__ == '__main__': check(*sys.argv[1:])
