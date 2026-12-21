"""Bounded local preflight for the existing capture, video and input workers."""
import ctypes
import http.client
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import psutil

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'tools'
ENCODER = ROOT / 'spikes/005-video/cpp/vplenc/bin/vplenc-warm.exe'


def reserve():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def listeners(ports):
    found = {}
    for row in psutil.net_connections('tcp4'):
        if row.laddr.port not in ports or row.raddr or not row.pid:
            continue
        try:
            with socket.create_connection(('127.0.0.1', row.laddr.port), timeout=.15):
                found[row.laddr.port] = (row.laddr.ip, row.pid)
        except OSError:
            pass
    return found


def get(port, resource):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    conn.request('GET', resource)
    response = conn.getresponse()
    if response.status != 200:
        raise RuntimeError((resource, response.status))
    return conn, response


def main(after=None):
    session = ctypes.c_ulong()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or not session.value:
        raise RuntimeError('Run in the interactive Windows session')
    with tempfile.TemporaryDirectory(prefix='rtc-lan-engine-', dir=os.environ['TMPDIR']) as scratch:
        root = Path(scratch)
        tools = root / 'tools'; tools.mkdir()
        (root / 'state').mkdir()
        (root / 'spikes/005-video/cpp/vplenc').mkdir(parents=True)
        for name in ('native_stream.py', 'input_server.py', 'warm_route.py', 'warm_cursor.py',
                     'capture_pool.py', 'warm_input.py'):
            shutil.copy2(TOOLS / name, tools / name)
        ports = {reserve() for _ in range(3)}
        if len(ports) != 3 or listeners(ports):
            raise RuntimeError('Could not reserve an isolated test range')
        http, keys, cursor = sorted(ports)
        cmd = lambda script, *args: [sys.executable, '-B', '-u', str(tools / script), *map(str, args)]
        worker = {
            'capture': cmd('native_stream.py', '--host', '127.0.0.1', '--port', http, '--cursor-port', cursor,
                           '--encoder', ENCODER, '--fps', 30, '--seconds', 55 if after else 16, '--kbps', 8000,
                           '--idr-file', root / 'idr', '--pointer-file', root / 'pointer', '--output-file', root / 'output',
                           '--log', root / 'encoder.log'),
            'input': cmd('input_server.py', '--host', '127.0.0.1', '--port', keys, '--output-file', root / 'output'),
        }
        children = []
        live = {}
        try:
            for label, args in worker.items():
                with (root / (label + '.log')).open('wb') as out:
                    env = dict(os.environ, S32_CURSOR_LOOPBACK='1', S32_GAME_CQP='0')
                    children.append(subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out,
                        stderr=subprocess.STDOUT, cwd=root, env=env, creationflags=subprocess.CREATE_NO_WINDOW))
            deadline = time.monotonic() + 9
            while time.monotonic() < deadline:
                live = listeners(ports)
                if set(live) == ports or any(p.poll() is not None for p in children):
                    break
                time.sleep(0.3)
            assert set(live) == ports and all(host == '127.0.0.1' for host, _ in live.values()), live
            con, resp = get(http, '/idr'); resp.read(); con.close()
            con, resp = get(http, '/live')
            frames = []
            try:
                for _ in range(6):
                    n, _pts = struct.unpack('<IQ', resp.read(12))
                    assert 0 < n < 5_000_000, n
                    payload = resp.read(n)
                    assert len(payload) == n
                    frames.append(payload)
            finally:
                con.close()
            with socket.create_connection(('127.0.0.1', keys), timeout=2) as sock:
                sock.sendall(b'n' + bytes([10]))
            # Decode the captured data to a null sink: no screenshots are persisted.
            proc = subprocess.run(['ffmpeg', '-hide_banner', '-v', 'error', '-xerror', '-f', 'h264',
                '-i', 'pipe:0', '-f', 'null', '-'], input=b''.join(frames), capture_output=True, timeout=10)
            assert proc.returncode == 0, proc.stderr
            print('ENGINE_READY session=%d captured=%d decoded_without_error loopback=%s' %
                  (session.value, len(frames), sorted(ports)), flush=True)
            if after is not None:
                after(http, keys, cursor)
        except Exception:
            for label in (*worker, 'encoder'):
                logfile = root / (label + '.log')
                if logfile.exists():
                    print(label, logfile.read_text(errors='replace')[-4500:], file=sys.stderr)
            raise
        finally:
            for child in children:
                if child.poll() is None:
                    subprocess.run(['taskkill.exe', '/PID', str(child.pid), '/T', '/F'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=9)
                    child.wait(timeout=6)
            # An encoder may have detached when the Python parent exited first.
            for _port, (_address, pid) in listeners(ports).items():
                if pid in {v[1] for v in live.values()}:
                    subprocess.run(['taskkill.exe', '/PID', str(pid), '/F'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
            assert not listeners(ports), 'trial listener survived teardown'


if __name__ == '__main__':
    main()
