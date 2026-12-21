"""Bounded multi-display preview for the established 147/xj-f test pair."""
import ctypes as c
import json
from pathlib import Path
import subprocess as sp
import socket
import sys
import threading
import time
import tkinter as tk

from s52_negative_screen import ROOT, RUN, OPENER, get, inp, rects, vdd, wait
from warm_input import InputRoute

HOST, PEER = '192.168.6.2', '192.168.6.3'
HTTP, UDP = 38760, 38761
INPUT = 38762
RULE = 'Hermes-WarmPreview-147'
READY = RUN / 'warm-preview-ready.json'


def ps(command):
    sp.run(['powershell.exe', '-NoProfile', '-Command', "$ErrorActionPreference='Stop';" + command],
           check=True, timeout=15)


def main():
    assert get('outputs') == {'count': 1, 'current': 0}
    assert rects() == [(0, 0, 1920, 1080)] and not vdd.find_display()[1]
    original, proc, root = None, None, None
    listener = control_thread = None
    stopping = threading.Event()
    control = '--control' in sys.argv
    deadline = time.monotonic() + 600
    try:
        assert vdd._pnp('enable') == 0
        name = wait(lambda: vdd.find_display()[0] if vdd.find_display()[1] else None, 20)
        original = vdd.current(name)
        assert original and vdd.set_mode(name, 1920, 1080, 60, -1920, 0) == 0
        wait(lambda: rects() == [(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)])
        root = tk.Tk()
        root.title('Warm preview')
        root.geometry('510x280+0+0')
        root.attributes('-topmost', True)
        title = tk.Label(root, font=('Microsoft YaHei UI', 24), fg='white', bg='#1469a4')
        title.pack(fill='both', expand=True)
        root.update()
        u = inp.user32
        hwnd = u.GetAncestor(root.winfo_id(), 2)
        u.SetWindowPos.argtypes = (c.c_void_p, c.c_void_p, c.c_int, c.c_int, c.c_int, c.c_int, c.c_uint)
        assert u.SetWindowPos(hwnd, c.c_void_p(-1), -1200, 370, 510, 280, 0x50)
        counts = {'click': 0, 'key': 0, 'wheel': 0}
        if control:
            title.bind('<Button-1>', lambda _: counts.update(click=counts['click'] + 1))
            root.bind('<KeyPress>', lambda _: counts.update(key=counts['key'] + 1))
            root.bind('<MouseWheel>', lambda _: counts.update(wheel=counts['wheel'] + 1))
        def redraw():
            if control:
                title.config(text=f"xj-f 左侧副屏 · 点击这里\n点击 {counts['click']}  键盘 {counts['key']}  滚轮 {counts['wheel']}")
                if any(counts.values()):
                    (RUN / 'warm-preview-input-result.json').write_text(json.dumps(counts), encoding='ascii')
            else:
                title.config(text=f'xj-f 左侧副屏\n\n多屏切换测试  {time.strftime("%H:%M:%S")}')
            root.after(180, redraw)
        redraw()
        root.update()
        assert u.GetAncestor(u.WindowFromPoint(inp._win.POINT(-960, 530)), 2) == hwnd
        ports = [('TCP', HTTP), ('UDP', UDP)] + ([('TCP', INPUT)] if control else [])
        for proto, port in ports:
            ps(f"New-NetFirewallRule -DisplayName '{RULE}-{proto}-{port}' -Direction Inbound -Action Allow "
               f"-Protocol {proto} -LocalAddress {HOST} -LocalPort {port} -RemoteAddress {PEER} -Profile Any | Out-Null")
        output = RUN / 'warm-preview-output.txt'
        output.write_text('0', encoding='ascii')
        cmd = [sys.executable, '-u', 'tools/native_stream.py', '--warm-displays', '--warm-peer', PEER,
               '--host', HOST, '--port', str(HTTP), '--udp-port', str(UDP), '--cursor-port', '0',
               '--output-file', str(output), '--encoder', 'spikes/005-video/cpp/vplenc/bin/vplenc-qpi28.exe',
               '--seconds', '610', '--fps', '60', '--log', str(RUN / 'warm-preview-encoder')]
        proc = sp.Popen(cmd, cwd=ROOT)
        if control:
            (RUN / 'warm-preview-input-result.json').unlink(missing_ok=True)
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((HOST, INPUT))
            listener.listen(2)
            listener.settimeout(.2)
            control_thread = threading.Thread(target=serve_input, args=(listener, output, stopping), daemon=True)
            control_thread.start()
        def health():
            if proc.poll() is not None or time.monotonic() >= deadline:
                root.destroy()
            else:
                root.after(200, health)
        READY.write_text(json.dumps({'expires': time.time() + max(0, deadline - time.monotonic()),
                                    'pid': proc.pid, 'target': hwnd, 'control': control}), encoding='ascii')
        print('PREVIEW_READY', flush=True)
        root.after(200, health)
        root.mainloop()
    finally:
        READY.unlink(missing_ok=True)
        stopping.set()
        if listener is not None:
            listener.close()
        if control_thread is not None:
            control_thread.join(timeout=2)
        try:
            if proc and proc.poll() is None:
                sp.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'], capture_output=True)
                proc.wait(timeout=5)
        finally:
            try:
                ps(f"Get-NetFirewallRule -DisplayName '{RULE}-*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule")
            finally:
                try:
                    name, active = vdd.find_display()
                    if active and original:
                        assert vdd.set_mode(name, *original) == 0
                finally:
                    assert vdd._pnp('disable') == 0
        assert wait(lambda: get('outputs') == {'count': 1, 'current': 0})
        print('PREVIEW_RESTORED', flush=True)


def serve_input(listener, output, stopping):
    def selected():
        try:
            return int(output.read_text(encoding='ascii'))
        except (OSError, ValueError):
            return None

    def release(stats):
        inp.release_buttons(stats)
        for vk in tuple(stats['_keys']):
            inp.key(vk, True)
            stats['_keys'].discard(vk)

    route = InputRoute(selected, inp.output_rect, inp.handle, release)
    while not stopping.is_set():
        try:
            conn, addr = listener.accept()
        except TimeoutError:
            continue
        except OSError:
            break
        if addr[0] != PEER:
            conn.close()
            continue
        with conn:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(.2)
            stats = dict.fromkeys(('move', 'rel', 'btn', 'wheel', 'key', 'bad', 'game', 'ping'), 0)
            stats['_keys'] = set()
            buf = b''
            try:
                while not stopping.is_set():
                    try:
                        chunk = conn.recv(4096)
                    except TimeoutError:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    while bytes([10]) in buf and not stopping.is_set():
                        line, buf = buf.split(bytes([10]), 1)
                        route(line.decode('ascii', 'ignore'), stats)
                    if len(buf) > 4096:
                        break
            except OSError:
                pass
            finally:
                release(stats)
                if stats['game']:
                    inp.game_off('preview disconnect')
                print('preview input closed', addr, stats, flush=True)


if __name__ == '__main__':
    main()
