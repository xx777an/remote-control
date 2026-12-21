"""Prove the game-mouse (relative) path end to end, on the box that will run the game.

Three independent claims, all measured -- nothing asserted:

1. WM_INPUT: relative injection (`r`) reaches the raw-input path that games read; absolute
   injection (`p`, i.e. SetCursorPos) does not. Measured by running tools/raw_probe.py
   --listen N in a child process and having this script be the only injector.
2. 1:1: with `g 1` (acceleration off) an injected 200 px moves the cursor 200 px; with
   acceleration on the same 200 px is amplified (that is the difference to report).
3. Restoration: `g 1` / `g 0` / disconnect all put the original SPI_GETMOUSE triple back.

Usage:
    python tools/game_mouse_test.py                # everything, ~25 s
    python tools/game_mouse_test.py --port 8850 --json out/game_mouse.json
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
user32 = ctypes.WinDLL('user32', use_last_error=True)


def accel():
    v = (ctypes.c_int * 3)()
    user32.SystemParametersInfoW(3, 0, ctypes.byref(v), 0)
    return [v[0], v[1], v[2]]


def accel_fresh():
    """Read the triple from a brand-new process: no per-process SPI cache can lie to us."""
    out = subprocess.run([sys.executable, '-c',
                          'import ctypes;v=(ctypes.c_int*3)();'
                          'ctypes.windll.user32.SystemParametersInfoW(3,0,ctypes.byref(v),0);'
                          'print(v[0],v[1],v[2])'],
                         capture_output=True, text=True).stdout.split()
    return [int(x) for x in out]


def cursor():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


class Sink:
    def __init__(self, port, host='127.0.0.1'):
        self.s = socket.create_connection((host, port))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        time.sleep(0.15)                      # let the server finish its connect nudge

    def send(self, line):
        self.s.sendall((line + '\n').encode())

    def close(self):
        self.s.close()


def run_probe(seconds, drive):
    """Start raw_probe --listen in a child, drive the sink for `seconds`, return its counters."""
    cmd = [sys.executable, os.path.join(HERE, 'raw_probe.py'), '--listen', str(seconds)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.2)                           # let it register its raw-input sink
    t0 = time.perf_counter()
    drive()
    drive_s = time.perf_counter() - t0
    out, _ = p.communicate(timeout=seconds + 15)
    total = [ln for ln in out.splitlines() if ln.startswith('TOTAL')]
    detail = [ln for ln in out.splitlines() if 'raw_events' in ln]
    return {'probe_out': out, 'total': total[-1] if total else '', 'samples': detail,
            'drive_s': round(drive_s, 2)}


def drive_relative(sink, n=20, step=10, gap=0.02):
    """20 x (10,0): a slow, human-ish rightward path -> 200 px in picture pixels."""
    for _ in range(n):
        sink.send('r %d 0' % step)
        time.sleep(gap)


def drive_absolute(sink, n=20):
    """20 absolute positions across the middle of the screen (what absolute mode sends)."""
    for i in range(n):
        nx = 4000 + i * 100
        sink.send('p %d 5000' % nx)
        time.sleep(0.02)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8850)
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--json', default=os.path.join(ROOT, 'out', 'game_mouse.json'))
    a = ap.parse_args()
    rep = {'host': a.host, 'port': a.port}

    print('== 1. WM_INPUT: relative vs absolute =========================================')
    before = accel_fresh()
    print('accel before:', before)

    def rel_drive():
        s = Sink(a.port, a.host)
        s.send('g 1')
        drive_relative(s, n=20, step=10)
        s.send('g 0')
        time.sleep(0.2)
        s.close()

    rep['relative'] = run_probe(7.0, rel_drive)
    print(rep['relative']['total'])

    def abs_drive():
        s = Sink(a.port, a.host)
        drive_absolute(s, n=20)
        time.sleep(0.2)
        s.close()

    rep['absolute'] = run_probe(7.0, abs_drive)
    print(rep['absolute']['total'])

    print('\n== 2. 1:1 mapping (200 px in, cursor out) ===================================')
    # acceleration ON (whatever the user has)
    s = Sink(a.port, a.host)
    user32.SetCursorPos(600, 500)
    time.sleep(0.15)
    c0 = cursor()
    s.send('r 200 0')
    time.sleep(0.35)
    c1 = cursor()
    rep['one_to_one_accel_on'] = {'from': c0, 'to': c1, 'dx': c1[0] - c0[0]}
    print('accel ON : 200 in -> %+d px  %s -> %s' % (c1[0] - c0[0], c0, c1))

    s.send('g 1')
    time.sleep(0.3)
    rep['accel_after_g1'] = accel_fresh()
    user32.SetCursorPos(600, 500)
    time.sleep(0.15)
    c0 = cursor()
    s.send('r 200 0')
    time.sleep(0.35)
    c1 = cursor()
    rep['one_to_one_accel_off'] = {'from': c0, 'to': c1, 'dx': c1[0] - c0[0]}
    print('accel OFF: 200 in -> %+d px  %s -> %s   (SPI_GETMOUSE=%s)'
          % (c1[0] - c0[0], c0, c1, rep['accel_after_g1']))

    # 10 x 20: ballistics amplify the sum even when each step is small
    user32.SetCursorPos(600, 500)
    time.sleep(0.15)
    c0 = cursor()
    for _ in range(10):
        s.send('r 20 0')
        time.sleep(0.02)
    time.sleep(0.3)
    c1 = cursor()
    rep['ten_by_20_accel_off'] = {'from': c0, 'to': c1, 'dx': c1[0] - c0[0]}
    print('accel OFF: 10x20 in -> %+d px' % (c1[0] - c0[0],))

    print('\n== 3. acceleration restored =================================================')
    s.send('g 0')
    time.sleep(0.3)
    rep['after_g0'] = accel_fresh()
    print('after g 0      :', rep['after_g0'])
    s.send('g 1')
    time.sleep(0.3)
    rep['during_g1'] = accel_fresh()
    s.close()                                  # no g 0: the disconnect must restore it
    time.sleep(0.4)
    rep['after_disconnect'] = accel_fresh()
    print('during g 1     :', rep['during_g1'])
    print('after hangup   :', rep['after_disconnect'])
    print('before         :', before)

    ok = (rep['after_g0'] == before and rep['after_disconnect'] == before)
    print('\nrestored to the original triple:', ok)

    os.makedirs(os.path.dirname(a.json), exist_ok=True)
    with open(a.json, 'w') as f:
        json.dump(rep, f, indent=1)
    print('report ->', a.json)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
