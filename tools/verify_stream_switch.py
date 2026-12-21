"""On xj-f, verify output switches on one streaming process and UDP socket (no input)."""
import argparse
from collections import defaultdict
import os
from pathlib import Path
import re
import socket
import struct
from statistics import median
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError

from s52_negative_screen import OPENER, ROOT, get as live_get, rects, vdd, wait
import json


def verify(http_port, udp_port, logpath, warm=False):
    def get(path):
        with OPENER.open(f'http://127.0.0.1:{http_port}/{path}', timeout=5) as res:
            return json.load(res)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        sk.connect(('127.0.0.1', udp_port))
        sk.settimeout(.15)

        def keyframe(previous):
            deadline = time.monotonic() + 7
            parts = defaultdict(dict)
            seen = set()
            last_hello = 0
            while time.monotonic() < deadline:
                if time.monotonic() - last_hello > .5:
                    sk.send(b'HELLO')
                    last_hello = time.monotonic()
                try:
                    data = sk.recv(2048)
                except TimeoutError:
                    continue
                if len(data) <= 24:
                    continue
                magic, epoch, frame, index, count, _, _ = struct.unpack_from('<IIIHHII', data)
                if magic != 0x4F534D32 or epoch == previous:
                    continue
                batch = parts[epoch, frame]
                batch[index] = data[24:]
                if len(batch) == count:
                    au = b''.join(batch[i] for i in range(count))
                    kinds = {au[m.end()] & 31 for m in re.finditer(b'\x00\x00\x01', au)
                             if m.end() < len(au)}
                    seen.update(kinds)
                    if {5, 7, 8} <= kinds:
                        return epoch
                    del parts[epoch, frame]
            raise RuntimeError(f'no complete keyframe after generation {previous}, NAL types={seen}')

        assert get('outputs') == {'count': 2, 'current': 0}
        if warm:
            assert get('warm-status') == {}
        epoch = keyframe(None)
        if warm:
            workers = wait(lambda: (s if set(s := get('warm-status')) == {'0', '1'} and
                                    all(v['running'] and v['frames'] > 0 for v in s.values()) else None))
            print('WARM_READY', workers, flush=True)
            wait(lambda: all(v['frames'] > workers[k]['frames'] for k, v in get('warm-status').items()), 4)
        try:
            get('output?n=2')
        except HTTPError as e:
            assert e.code == 400
        else:
            raise AssertionError('invalid output accepted')
        assert get('output?n=0') == {'output': 0, 'restarting': False}
        values = []
        before = 0 if warm else logpath.read_text(errors='replace').count('DXGI rect=')
        for output in (1, 0, 1, 0, 1, 0):
            started = time.perf_counter()
            assert get('output?next=1') == {'output': output, 'restarting': not warm}
            new_epoch = keyframe(epoch)
            ms = round((time.perf_counter() - started) * 1000)
            assert new_epoch == (epoch + 1) & 0xFFFFFFFF, (new_epoch, epoch)
            epoch = new_epoch
            assert get('outputs')['current'] == output
            source = Path(f'{logpath}.output-{output}') if warm else logpath
            candidates = [line for line in source.read_text(errors='replace').splitlines() if line.startswith('DXGI rect=')]
            assert len(candidates) == (1 if warm else before + 1), candidates
            expected = 'rect=-1920,0,0,1080' if output else 'rect=0,0,1920,1080'
            assert expected in candidates[-1], candidates[-1]
            before += 1
            values.append(ms)
            print(f'output={output} epoch={epoch:08x} request_to_complete_idr_ms={ms}', flush=True)
        if warm:
            final = get('warm-status')
            for i, first in workers.items():
                assert final[i]['pid'] == first['pid'] and final[i]['frames'] > first['frames'] and final[i]['running']
            sk.send(b'BYE')
            wait(lambda: get('warm-status') == {})
            assert not list(logpath.parent.glob('*.idr'))
            print('WARM_RELEASED', final, flush=True)
        print(f'SWITCH_PASS samples={len(values)} median_ms={median(values):g} max_ms={max(values)}', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--warm', action='store_true')
    args = ap.parse_args()
    assert not (args.live and args.warm)
    assert live_get('outputs') == {'count': 1, 'current': 0}
    assert rects() == [(0, 0, 1920, 1080)] and not vdd.find_display()[1]
    original = None
    proc = None
    animations = []
    with TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
        td = Path(folder)
        try:
            assert vdd._pnp('enable') == 0
            name = wait(lambda: vdd.find_display()[0] if vdd.find_display()[1] else None, 20)
            original = vdd.current(name)
            assert original and vdd.set_mode(name, 1920, 1080, 60, -1920, 0) == 0
            wait(lambda: rects() == [(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)])
            if args.live:
                verify(8860, 8861, ROOT / 'tmp/run/encoder.log')
            else:
                log = td / 'encoder.log'
                cmd = [sys.executable, '-u', 'tools/native_stream.py', '--encoder',
                       'spikes/005-video/cpp/vplenc/bin/vplenc-qpi28.exe', '--port', '18760',
                       '--udp-port', '18761', '--cursor-port', '0', '--output-file', str(td / 'output.txt'),
                       '--idr-file', str(td / 'idr.txt'), '--pointer-file', str(td / 'pointer.txt'),
                       '--log', str(log), '--fps', '60', '--seconds', '30']
                if args.warm:
                    cmd += ['--warm-displays']
                    for position in ('200,150', '-1700,150'):
                        animations.append(sp.Popen([sys.executable, 'tools/anim_window.py',
                                                   f'--pos={position}', '--size=360,180', '--seconds=25'],
                                                  cwd=ROOT, stdout=sp.DEVNULL, stderr=sp.DEVNULL))
                with (td / 'stream.log').open('wb') as output:
                    proc = sp.Popen(cmd, cwd=ROOT, stdout=output, stderr=sp.STDOUT)
                time.sleep(1.8)
                try:
                    verify(18760, 18761, log, warm=args.warm)
                    assert proc.poll() is None
                finally:
                    print((td / 'stream.log').read_text(errors='replace'), flush=True)
                    if log.exists():
                        print('\n'.join(log.read_text(errors='replace').splitlines()[-20:]), flush=True)
        finally:
            for animation in animations:
                if animation.poll() is None:
                    sp.run(['taskkill.exe', '/PID', str(animation.pid), '/T', '/F'], capture_output=True)
            if proc and proc.poll() is None:
                sp.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
                proc.wait(timeout=5)
            try:
                if args.live and live_get('outputs')['current'] != 0:
                    live_get('output?n=0')
            finally:
                try:
                    name, active = vdd.find_display()
                    if name and active and original:
                        assert vdd.set_mode(name, *original) == 0
                finally:
                    assert vdd._pnp('disable') == 0
            wait(lambda: rects() == [(0, 0, 1920, 1080)] and not vdd.find_display()[1])
            assert wait(lambda: live_get('outputs') == {'count': 1, 'current': 0})
            print('RESTORED physical main only, capture index 0', flush=True)


if __name__ == '__main__':
    main()
