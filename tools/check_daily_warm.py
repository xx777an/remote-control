"""Warm route integration check on the active dual-screen desktop, no input injection."""
import json
import ctypes as ct
import socket
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

from s52_negative_screen import ROOT, OPENER, inp, wait


def check(http, udp, cursor):
    def get(path):
        with OPENER.open(f'http://127.0.0.1:{http}/{path}', timeout=3) as r:
            return json.load(r)

    def cursor_magic(output):
        try:
            with socket.create_connection(('127.0.0.1', cursor), timeout=.4) as c:
                inp.user32.SetCursorPos(-940 if output else 980, 530)
                return c.makefile('rb').read(4) == (0x43555253).to_bytes(4, 'little')
        except OSError:
            return False

    assert get('outputs')['count'] == 2
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
        c.connect(('127.0.0.1', udp))
        c.settimeout(.3)
        c.send(b'HELLO')
        def ready():
            c.send(b'REQIDR')
            d = get('warm-status')
            return d if len(d) == 2 and all(v['running'] and v['frames'] > 0 for v in d.values()) else None
        first = wait(ready, 12)
        assert wait(lambda: cursor_magic(0), 3)
        for output in [1, 0, 1, 0]:
            c.send(b'HELLO')
            assert get(f'output?n={output}') == {'output': output, 'restarting': False}
            assert wait(lambda: cursor_magic(output), 3)
        second = get('warm-status')
        assert {k: v['pid'] for k, v in first.items()} == {k: v['pid'] for k, v in second.items()}
        c.send(b'BYE')
        assert wait(lambda: get('warm-status') == {}, 8)
        print('PASS cursor and unchanged encoder PIDs', first, second, flush=True)


def main():
    if '--live' in sys.argv:
        check(8860, 8861, 8851)
        return
    with TemporaryDirectory() as root:
        root = Path(root)
        log = root / 'stream.log'
        with log.open('wb') as f:
            proc = sp.Popen([sys.executable, '-u', 'tools/native_stream.py', '--warm-displays',
                             '--encoder', 'spikes/005-video/cpp/vplenc/bin/vplenc-warm.exe',
                             '--port', '28760', '--udp-port', '28761', '--cursor-port', '28751',
                             '--output-file', str(root / 'output.txt'), '--log', str(root / 'encoder')],
                            cwd=ROOT, stdout=f, stderr=f, creationflags=sp.CREATE_NO_WINDOW)
        try:
            wait(lambda: OPENER.open('http://127.0.0.1:28760/outputs', timeout=.3).close() is None, 5)
            check(28760, 28761, 28751)
        finally:
            sp.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
            proc.wait(timeout=4)
            print(log.read_text(errors='replace'), flush=True)


if __name__ == '__main__':
    point = inp._win.POINT()
    assert inp.user32.GetCursorPos(ct.byref(point))
    try:
        main()
    finally:
        inp.user32.SetCursorPos(point.x, point.y)
