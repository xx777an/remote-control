"""Private Win32 viewer regression. Only synthetic IDRs and a loopback UDP socket.

python -B tools/check_same_hwnd_stream_geometry.py VIEWER_EXE FFMPEG_EXE
--same-epoch keeps one UDP stream and advances frame IDs; each IDR has in-band SPS/PPS.
--negative-control introduces a stale viewport into a COPY of the 4K resize dump.
Each invocation keeps its logs, coded frames and pre-Present BMPs under tmp/.
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time

from PIL import Image
from check_lan_cursor_pixels import check, client_size, launch, owned_window, private_control, require
from check_native_viewer_window import WM_CLOSE, find_child, rect, resize, send, shown, to_screen, wait

STAGES = [('1920x1080', 'red'), ('3840x2160', 'lime'), ('1920x1080', 'blue')]
SIZES = [(640, 450), (864, 336), (480, 480)]


def encode(ffmpeg, root, env):
    aus = []
    for i, (size, color) in enumerate(STAGES):
        path = root / f'{i}-{size}.h264'
        sp.run([str(ffmpeg), '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                f'color=c={color}:s={size}:r=1,drawbox=x=iw/2:y=ih/2:w=iw/2:h=ih/2:c=white:t=fill',
                '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-threads', '1',
                '-g', '1', '-preset', 'ultrafast', '-tune', 'zerolatency', '-f', 'h264', str(path)],
               cwd=root, env=env, check=True, timeout=20, creationflags=sp.CREATE_NO_WINDOW)
        aus.append(path.read_bytes())
    return aus


def publish(sock, peer, epoch, frame_id, pts, au):
    fragments = [au[n:n+1200] for n in range(0, len(au), 1200)]
    for i, data in enumerate(fragments):
        sock.sendto(struct.pack('<IIIHHII', 0x4f534d32, epoch, frame_id, i, len(fragments), pts, 0) + data, peer)


def next_dump(root, done, last, pts, size):
    # Unlike the cursor test, decoded advances once per coded frame. Ignore in-flight
    # old sizes, but never accept a previous stream's repaint or an old dump.
    csv = root / 'frames/seq.csv'
    observed = None
    end = time.monotonic() + 5
    while time.monotonic() < end:
        check(done(0) is None, 'viewer exited while waiting for backbuffer')
        for line in csv.read_bytes().splitlines(keepends=True)[1:] if csv.exists() else ():
            if not line.endswith(b'\n'):
                break
            seq, stamp, decoded = map(int, line.split(b',')[:3])
            if seq <= last:
                continue
            last = seq
            with Image.open(root / f'frames/{seq:06d}.bmp') as bmp:
                observed = (seq, stamp, decoded, bmp.size)
                if stamp == pts and bmp.size == size:
                    return seq, decoded, bmp.convert('RGB')
        time.sleep(.02)
    raise RuntimeError(f'no fresh backbuffer pts={pts}, size={size}; last observed={observed}')


def strip_bottom(hwnd):
    bar = find_child(hwnd, None, 'RTCDisplayTabs', None)
    if not bar or not shown(bar):
        return 0
    origin = w.POINT()
    require(to_screen(hwnd, c.byref(origin)))
    return rect(bar)[3] - origin.y


def verify(image, top, stage):
    width, height = image.size
    room = height - top
    dw, dh = min(width, room*16//9), min(room, width*9//16)
    x, y = (width-dw)//2, top + (room-dh)//2
    expected = x, y, x+dw, y+dh
    actual = image.getbbox()
    # Some builds draw a one-pixel black outline inside the outermost client pixels.
    check(actual and max(abs(a-b) for a, b in zip(expected, actual)) <= 1,
          f'wrong picture bounds: expected={expected} actual={actual} top={top}')
    # Check both sides of the right/bottom-half fiducial and outer corners. A
    # stale source crop can fill the correct rectangle yet lose the white marker.
    for v in (.05, .48, .52, .95):
        for u in (.05, .48, .52, .95):
            point = (x + int(dw*u), y + int(dh*v))
            rgb = image.getpixel(point)
            ok = min(rgb) > 205 if u > .5 and v > .5 else (
                rgb[stage] > 180 and max(rgb[(stage+1)%3], rgb[(stage+2)%3]) < 65)
            check(ok, f'wrong generation/crop at {point}: RGB={rgb}, stage={stage}')
    return actual


def exercise(viewer, root, env, aus, negative, same_epoch):
    failures = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, private_control():
        sock.bind(('127.0.0.1', 0))
        sock.settimeout(6)
        args = ['--udp', f'127.0.0.1:{sock.getsockname()[1]}', '--borderless', '--x', '50', '--y', '50',
                '--w', '640', '--h', '450', '--dump-every', '1', '--dump-dir', 'frames', '--json', 'stats.json', '--seconds', '50']
        with launch(viewer, args, root, env, root/'viewer.log') as (pid, done):
            hello, peer = sock.recvfrom(128)
            check(peer[0] == '127.0.0.1' and hello == b'HELLO', 'unexpected viewer handshake')
            h = wait(lambda: owned_window(pid), 'private viewer window')
            print(f'pid={pid} HWND={h:#x}', flush=True)
            last, size = -1, SIZES[0]
            for i, au in enumerate(aus):
                check(owned_window(pid) == h, 'viewer HWND changed')
                epoch, frame_id = (1, i) if same_epoch else (1 + i, 0)
                pts = (i + 1) * 90000
                publish(sock, peer, epoch, frame_id, pts, au)
                for resized in ([False, True] if i else [False]):
                    check(owned_window(pid) == h, 'viewer HWND changed')
                    if resized:
                        size = SIZES[i]
                        left, top, right, bottom = rect(h)
                        cw, ch = client_size(h)
                        require(resize(h, None, 0, 0, size[0]+right-left-cw, size[1]+bottom-top-ch, 0x4016))
                    wait(lambda: client_size(h) == size, f'client={size}')
                    label = f'{STAGES[i][0]} epoch={epoch} frame={frame_id} pts={pts} resized={resized} client={size}'
                    try:
                        last, decoded, im = next_dump(root, done, last, pts, size)
                        check(owned_window(pid) == h and client_size(h) == im.size, 'window/buffer mismatch')
                        check(decoded == i+1, f'unexpected decode count={decoded}')
                        if negative and i == 1 and resized:
                            # Keep the genuine BMP on disk and retain the correct canvas size.
                            stale = im.resize((im.width//2, im.height//2))
                            im = Image.new('RGB', im.size)
                            im.paste(stale)
                        bounds = verify(im, strip_bottom(h), i)
                        print(f'PASS {label} seq={last} bounds={bounds}', flush=True)
                    except RuntimeError as exc:
                        failures.append(f'{label}: {exc}')
                        print('FAIL', failures[-1], flush=True)
            send(pid, h, WM_CLOSE)
            check(done(5000) == 0, 'viewer failed to exit cleanly')
    stats = json.loads((root/'stats.json').read_text())
    check(stats['decode_mode'] == 'd3d11' and stats['decoded'] == 3 and stats['video'] == [1920, 1080], str(stats))
    check(not failures, '; '.join(failures))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('viewer', type=Path)
    ap.add_argument('ffmpeg', type=Path)
    ap.add_argument('--negative-control', action='store_true')
    ap.add_argument('--same-epoch', action='store_true', help='change resolution in-band on one output')
    args = ap.parse_args()
    viewer, ffmpeg = [p.resolve(strict=True) for p in (args.viewer, args.ffmpeg)]
    scratch = Path(__file__).resolve().parents[1] / 'tmp' / 'same-hwnd-geometry'
    scratch.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=scratch))
    system = os.environ['SystemRoot']
    env = dict(SystemRoot=system, WINDIR=system, PATH=str(Path(system)/'System32'), TEMP=str(root), TMP=str(root))
    print(f'evidence={root} viewer={viewer} sha256={hashlib.sha256(viewer.read_bytes()).hexdigest()}', flush=True)
    exercise(viewer, root, env, encode(ffmpeg, root, env), args.negative_control, args.same_epoch)
    print('PASS same-HWND switch and resize (' + ('same epoch' if args.same_epoch else 'distinct epochs') + ')')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        sys.exit(str(exc))
