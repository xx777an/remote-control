"""Replay the first 60 QSV access units into Edge/libwebrtc. No transcoding of the sample."""
import functools, http.server, json, pathlib, secrets, subprocess, tempfile, threading, time
P=pathlib.Path(__file__).resolve().parent
SRC=P.parent/'005-video/cpp/vplenc/out/s24/paced.h264'
EDGE=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
def main():
    units=json.loads(subprocess.check_output(['ffprobe','-v','error','-read_intervals','%+#60','-show_packets','-show_entries','packet=pos,size,flags','-of','json',str(SRC)]))['packets']; assert len(units)==60 and 'K' in units[0]['flags']
    with SRC.open('rb') as f: blob=f.read(int(units[-1]['pos'])+int(units[-1]['size']))
    key='/'+secrets.token_urlsafe(20)+'/'; result=[]; event=threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            routes={key:('text/html',(P/'minimal.html').read_bytes()),key+'units':('application/json',json.dumps(units).encode()),key+'sample':('application/octet-stream',blob)}
            if self.path not in routes:return self.send_error(404)
            mime,b=routes[self.path];self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
        def do_POST(self):
            if self.path!=key+'result':return self.send_error(404)
            result.append(json.loads(self.rfile.read(min(int(self.headers['Content-Length']),65536))));self.send_response(204);self.end_headers();event.set()
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as server,tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        threading.Thread(target=server.serve_forever,daemon=True).start();p=subprocess.Popen([EDGE,'--headless','--no-first-run','--disable-background-timer-throttling','--autoplay-policy=no-user-gesture-required','--user-data-dir='+profile,f'http://127.0.0.1:{server.server_port}{key}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            if not event.wait(50):raise TimeoutError('Edge did not return a result')
        finally:p.terminate();p.wait(timeout=10);server.shutdown()
    print(json.dumps(result[0],indent=2)); assert result[0].get('ok');(P/'result.json').write_text(json.dumps(result[0],indent=2))
if __name__=='__main__':main()
