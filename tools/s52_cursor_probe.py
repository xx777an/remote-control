"""Compare wire and Windows cursor metadata on identical targets, without clicking."""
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
import tkinter as tk
import time
import winreg

from input_server import dxgi_output_rect
from activate_daily_host import get

ROOT = Path(__file__).resolve().parents[1]
u = c.windll.user32
for name, result, args in [('WindowFromPoint', w.HWND, [w.POINT]),
                           ('GetAncestor', w.HWND, [w.HWND, w.UINT]),
                           ('GetDpiForWindow', w.UINT, [w.HWND]),
                           ('GetDpiForSystem', w.UINT, [])]:
    f = getattr(u, name)
    f.restype, f.argtypes = result, args


class Cursor(c.Structure):
    _fields_ = [('size', w.DWORD), ('flags', w.DWORD), ('handle', w.HANDLE), ('pos', w.POINT)]


class Icon(c.Structure):
    _fields_ = [('icon', w.BOOL), ('x', w.DWORD), ('y', w.DWORD), ('mask', w.HANDLE), ('color', w.HANDLE)]


class Bitmap(c.Structure):
    _fields_ = [('kind', w.LONG), ('width', w.LONG), ('height', w.LONG), ('stride', w.LONG),
                ('planes', w.WORD), ('bits', w.WORD), ('ptr', c.c_void_p)]


def system_shape():
    ci = Cursor(c.sizeof(Cursor))
    assert u.GetCursorInfo(c.byref(ci)) and ci.flags == 1
    ii = Icon()
    assert u.GetIconInfo(w.HANDLE(ci.handle), c.byref(ii))
    try:
        bm = Bitmap()
        assert c.windll.gdi32.GetObjectW(w.HANDLE(ii.color or ii.mask), c.sizeof(bm), c.byref(bm))
        return [hex(ci.handle), bm.width, bm.height if ii.color else bm.height // 2, ii.x, ii.y]
    finally:
        for handle in (ii.mask, ii.color):
            if handle:
                c.windll.gdi32.DeleteObject(w.HANDLE(handle))


def wire(sock, gui, expected=None, require_xor=False):
    pending = bytearray()
    deadline = time.monotonic() + 1.5
    shape = None
    count = 0
    shapes = {}
    invert = set()
    positions = []
    while time.monotonic() < deadline:
        gui.update()
        try:
            data = sock.recv(65536)
        except socket.timeout:
            continue
        if not data:
            raise EOFError('encoder cursor closed')
        pending += data
        while len(pending) >= 5:
            magic, kind = struct.unpack_from('<IB', pending)
            assert magic == 0x43555253
            if kind == 1:
                if len(pending) < 27:
                    break
                sid, typ, width, height, pitch, hx, hy, n = struct.unpack_from('<IIHHHhhI', pending, 5)
                size = 27 + n
                if len(pending) < size:
                    break
                px = bytes(pending[27:size])
                shape = [hex(sid), typ, width, height, hx, hy, hashlib.sha256(px).hexdigest()[:12]]
                shapes[sid] = shape
                if typ == 3 and any(px[i+3] == 255 and any(px[i:i+3]) for i in range(0, len(px), 4)):
                    invert.add(sid)
                count += 1
            else:
                size = {2: 14, 4: 9}[kind]
                if len(pending) < size:
                    break
                if kind == 2:
                    x, y, visible, sid = struct.unpack_from('<hhBI', pending, 5)
                    if visible and sid in shapes:
                        sampled = shapes[sid]
                        if expected == (x + sampled[4], y + sampled[5]):
                            positions.append(sampled)
            del pending[:size]
    if expected is not None:
        assert positions, f'never received visible hotspot at {expected}; last shape {shape}'
        assert all(s == positions[0] for s in positions), positions
        shape = positions[-1]
    assert shape is not None, 'no shape in cursor stream'
    if require_xor:
        assert int(shape[0], 16) in invert, f'cursor has no nontrivial XOR pixels: {shape}'
    return shape, count


def probe(encoder, kind, verify_pos=False, edge=False, require_xor=False):
    assert get('warm-status') == {}, 'daily video in use'
    assert get('outputs')['count'] == 2
    prev = w.POINT()
    assert u.GetCursorPos(c.byref(prev))
    root = tk.Tk()
    root.withdraw()
    procs, targets = [], []
    try:
        for index in range(2):
            x, y, _, _ = dxgi_output_rect(index)
            top = tk.Toplevel(root)
            top.overrideredirect(True)
            top.attributes('-topmost', True)
            top.configure(bg='#204090', cursor=kind)
            top.update()
            hwnd = u.GetAncestor(w.HWND(top.winfo_id()), 2)
            shift, point = (0, 1) if edge else (160, 230)
            assert u.SetWindowPos(w.HWND(hwnd), w.HWND(-1), x+shift, y+shift, 280, 180, 0x0010 | 0x0040)
            targets.append((hwnd, x+point, y+point))
        for index in range(2):
            port = 28751+index
            log = ROOT / f'tmp/run/cursor-probe-{index}.log'
            with log.open('wb') as f:
                process = sp.Popen([encoder, '--output', str(index), '--fps', '30', '--kbps', '4000',
                                    '--seconds', '14', '--out', 'NUL', '--cursor-port', str(port),
                                    '--cursor-default', '0'], stdout=f, stderr=f, cwd=ROOT,
                                   env=dict(os.environ, S32_CURSOR_LOOPBACK='1', S32_PTR_DEBUG='1'),
                                   creationflags=sp.CREATE_NO_WINDOW)
            procs.append(process)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Control Panel\\Cursors') as key:
            print('arrow theme', winreg.QueryValueEx(key, 'Arrow')[0], 'system dpi', u.GetDpiForSystem(), flush=True)
        samples = []
        for index in (0, 1, 0, 1):
            assert get('warm-status') == {}, 'daily session started during probe'
            hwnd, x, y = targets[index]
            assert u.GetAncestor(u.WindowFromPoint(w.POINT(x, y)), 2) == hwnd
            for _ in range(20):
                try:
                    sock = socket.create_connection(('127.0.0.1', 28751+index), .15)
                    break
                except OSError:
                    root.update()
                    time.sleep(.12)
            else:
                raise RuntimeError(f'encoder {index} did not listen')
            with sock:
                assert u.SetCursorPos(x, y)
                for _ in range(12):
                    root.update()
                    time.sleep(.015)
                assert u.SetCursorPos(x+3, y+2)
                point = w.POINT()
                assert u.GetCursorPos(c.byref(point)) and (point.x, point.y) == (x+3, y+2)
                cur = system_shape()
                x0, y0, _, _ = dxgi_output_rect(index)
                data, count = wire(sock, root, (x+3-x0, y+2-y0) if verify_pos else None, require_xor)
                sample = dict(output=index, dpi=u.GetDpiForWindow(w.HWND(hwnd)), system=cur, wire=data, shapes=count)
                samples.append(sample)
                print(json.dumps(sample), flush=True)
        return samples
    finally:
        root.destroy()
        u.SetCursorPos(prev.x, prev.y)
        for process in procs:
            process.terminate()
            process.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('encoder')
    parser.add_argument('--cursor', default='arrow')
    parser.add_argument('--match', action='store_true')
    parser.add_argument('--position', action='store_true')
    parser.add_argument('--edge', action='store_true')
    parser.add_argument('--xor', action='store_true')
    args = parser.parse_args()
    samples = probe(args.encoder, args.cursor, args.position, args.edge, args.xor)
    assert samples[0]['system'] == samples[2]['system'] and samples[1]['system'] == samples[3]['system']
    stable = len({tuple(s['wire']) for s in samples}) == 1
    print('MATCH' if stable else 'DIFFER', flush=True)
    if args.match:
        assert stable, 'same target cursor produced different wire shapes'
