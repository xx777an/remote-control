"""A streamer that answers X-Stamp: 1 makes the viewer print the frame latency breakdown.

The viewer appends ?t=1 to every live URL.  A server that understands it replies with two
durations in a 28-byte AU header, flagged by the top bit of the length: how long the host
held the frame before writing it, and how long it sat in the engine's queue.  Neither is a
clock reading, so the two machines need not agree on the time.  A server that sends the
plain 12-byte header still decodes and prints no latency line.
"""
import io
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
        'testsrc2=size=320x180:rate=30', '-frames:v', '90', '-c:v', 'libx264',
        '-tune', 'zerolatency', '-g', '150', '-bf', '0', '-x264-params', 'aud=1:scenecut=0',
        '-f', 'h264', 'pipe:1'], timeout=10)
    frames = list(units(io.BytesIO(stream)))
    assert len(frames) == 90 and [i for i, au in enumerate(frames) if is_idr(au)] == [0]
    stop = threading.Event()

    class Stream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            if 't=1' in self.path:
                self.send_header('X-Stamp', '1')
            self.end_headers()
            for i, au in enumerate(frames):
                # 4 ms in the encoder, 1 ms in the engine queue: the viewer should read
                # those two back (plus its own decode/present time).
                head = struct.pack('<IQQQ', len(au) | 0x80000000, i * 3000, 4000, 1000) \
                    if 't=1' in self.path else struct.pack('<IQ', len(au), i * 3000)
                self.wfile.write(head + au)
                self.wfile.flush()
                if stop.wait(1 / 30):
                    return

    with ThreadingHTTPServer(('127.0.0.1', 0), Stream) as server, tempfile.TemporaryDirectory() as tmp:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            out = Path(tmp) / 'out.txt'
            p = subprocess.run([viewer, '--url', 'http://127.0.0.1:%d/live' % server.server_port,
                                '--seconds', '4', '--nopresent'],
                               capture_output=True, timeout=40, cwd=tmp)
            text = (p.stdout + p.stderr).decode('utf-8', 'replace')
            out.write_text(text, encoding='utf-8')
        finally:
            stop.set()
            server.shutdown()
    line = [l for l in text.splitlines() if 'age-at-present' in l]
    assert line, text[-1500:]
    values = [float(l.split('p50=')[1].split()[0]) for l in line]
    assert values and max(values) < 250, values
    # A late reconnect can land on the plain 12-byte path, which carries no host times; every
    # block that did carry them must show the 4 ms + 1 ms we sent.
    assert sum(1 for v in values if v >= 4.0) >= len(values) - 1, \
        ('the encoder and queue times must show through: %s' % values)
    print('stamped header accepted, age-at-present p50 samples:', len(values),
          'min median %.1f ms, max median %.1f ms' % (min(values), max(values)))


if __name__ == '__main__':
    check(*sys.argv[1:])
