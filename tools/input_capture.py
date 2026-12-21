"""Log the client's input protocol lines to a file, so what the client *sends* can be inspected
without injecting anything. Used by the game-mouse tests.

    python tools/input_capture.py --port 8851 --seconds 30 --out out/client_input.log
"""
import argparse
import socket
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8851)
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--seconds', type=float, default=30.0)
    ap.add_argument('--out', default='out/client_input.log')
    a = ap.parse_args()
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((a.host, a.port))
    srv.listen(1)
    srv.settimeout(a.seconds)
    print('capture on %s:%d -> %s' % (a.host, a.port, a.out), flush=True)
    t0 = time.perf_counter()
    try:
        conn, addr = srv.accept()
    except socket.timeout:
        print('no client connected', flush=True)
        return 1
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    print('client', addr, flush=True)
    with open(a.out, 'w', encoding='utf-8') as f:
        buf = b''
        while time.perf_counter() - t0 < a.seconds:
            try:
                chunk = conn.recv(4096)
            except (ConnectionResetError, OSError):
                break
            if not chunk:
                break
            buf += chunk
            while b'\n' in buf:
                line, buf = buf.split(b'\n', 1)
                rec = '%.3f %s' % (time.perf_counter() - t0, line.decode('ascii', 'ignore'))
                print(rec, flush=True)
                f.write(rec + '\n')
                f.flush()
    conn.close()
    print('capture done', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
