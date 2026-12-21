"""Controller process for a bounded, authorized LAN integration probe."""
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor


def main():
    config, viewer = map(Path, sys.argv[1:])
    credential = sys.stdin.readline(16).strip()
    if not re.fullmatch(r'-|[0-9]{6}', credential):
        raise RuntimeError('missing fixture credential')
    peer, = json.loads(config.read_text())['peers']
    command = [sys.executable, '-B', str(config.with_name('lan_backend.py')), str(config)]
    with ThreadPoolExecutor(1) as pool, subprocess.Popen(command, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as backend:
        def send(line):
            backend.stdin.write(line.encode('ascii') + bytes([10])); backend.stdin.flush()
        def expect(marker):
            line = pool.submit(backend.stdout.readline).result(timeout=6).decode('ascii').strip()
            if line != marker and not (marker.endswith(' ') and line.startswith(marker)):
                raise RuntimeError('unexpected controller state ' + line)
            return line.split()[1:]
        try:
            expect('READY')
            send(f'CONNECT {peer} {credential}')
            video, input_port, cursor = map(int, expect('VIEW '))
            flags = ['--url', f'http://127.0.0.1:{video}/live', '--control', f'127.0.0.1:{video}',
                     '--cursor-host', f'127.0.0.1:{cursor}', '--cursor-shape', 'host', '--seconds', '5', '--nopresent']
            with socket.create_connection(('127.0.0.1', input_port), timeout=3) as sock:
                sock.sendall(b'n' + bytes([10]))
                run = subprocess.run([str(viewer), *flags], cwd=viewer.parent,
                        timeout=19, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            text = run.stdout.decode(errors='replace')
            n = max(map(int, re.findall(r'decoded\s*=\s*(\d+)', text)), default=0)
            if run.returncode or n == 0 or 'decode_mode:d3d11' not in text:
                raise RuntimeError('viewer failed: ' + text[-3500:])
            send('END'); expect('CLOSED')
            print(f'LAN_D3D11 decoded={n} clean=1', flush=True)
        finally:
            try:
                send('QUIT'); backend.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                backend.kill(); backend.wait()


if __name__ == '__main__':
    main()
