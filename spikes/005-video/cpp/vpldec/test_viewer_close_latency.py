"""Measure the real viewer's close boundary; no panel, live peer or input desktop.

Run with a viewer exe and either 'exit' (old panel predicate) or 'window'.
Requires Windows, pywin32 and ffmpeg with libx264. Only synthetic localhost video.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import win32event
import win32gui
import win32process

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'windows-client-lan'))
from probe_numeric_private_clipboard import Station, DESKTOP


def owned(hwnd, pid):
    return bool(win32gui.IsWindow(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and win32gui.GetClassName(hwnd) == 'vpldec-s42')


def run(exe, predicate, tmp):
    au = subprocess.check_output(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
        'color=c=blue:s=320x240:r=15', '-frames:v', '1', '-c:v', 'libx264', '-tune',
        'zerolatency', '-f', 'h264', 'pipe:1'])
    parked, release = threading.Event(), threading.Event()

    class Stream(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/live':
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            for i in range(16):
                self.wfile.write(struct.pack('<IQ', len(au), i * 66667) + au)
                time.sleep(.035)
            parked.set()
            release.wait(18)  # No EOF: exercise a real blocked HTTP read during teardown.

    station = Station()
    name = 'RTCClose-' + uuid4().hex
    with station.private(name) as desk, ThreadingHTTPServer(('127.0.0.1', 0), Stream) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        si = win32process.STARTUPINFO()
        si.lpDesktop = name + '\\' + DESKTOP
        metrics = Path(tmp) / 'stats.json'
        args = [str(exe), '--url', f'http://127.0.0.1:{http.server_port}/live',
                '--seconds', '30', '--json', str(metrics)]
        env = {k: v for k, v in os.environ.items() if not k.startswith('RTC_')}
        env['LOCALAPPDATA'] = tmp
        proc, thread, pid, _ = win32process.CreateProcess(str(exe), subprocess.list2cmdline(args),
            None, None, False, subprocess.CREATE_NO_WINDOW, env, tmp, si)
        thread.Close()
        try:
            assert parked.wait(8), 'viewer did not consume fixture response'
            station.assert_current(name, desk)
            wins = []
            win32gui.EnumDesktopWindows(desk, lambda h, _: wins.append(h) if owned(h, pid) else None, None)
            assert len(wins) == 1, f'expected one owned viewer HWND; got {wins}'
            hwnd, = wins
            # This is the command posted by the native caption close button.
            start = time.perf_counter()
            win32gui.PostMessage(hwnd, 0x112, 0xF060, 0)  # WM_SYSCOMMAND, SC_CLOSE
            while win32gui.IsWindow(hwnd):
                assert time.perf_counter() - start < 5, 'HWND still present'
                time.sleep(.002)
            gone_ms = (time.perf_counter() - start) * 1000
            assert win32event.WaitForSingleObject(proc, 15000) == 0, 'viewer failed to exit'
            exit_ms = (time.perf_counter() - start) * 1000
            assert win32process.GetExitCodeProcess(proc) == 0
            stats = json.loads(metrics.read_bytes())
            assert stats['presented'] > 0, 'test did not reach viewing state'
            print(f"presented={stats['presented']} hwnd_gone_ms={gone_ms:.1f} exit_ms={exit_ms:.1f}")
            assert (exit_ms if predicate == 'exit' else gone_ms) < 500, predicate + ' exceeded 500 ms'
        finally:
            release.set()
            if win32event.WaitForSingleObject(proc, 1000) != 0:
                win32process.TerminateProcess(proc, 1)
                win32event.WaitForSingleObject(proc, 3000)
            proc.Close()
            http.shutdown()


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('viewer', type=Path)
    ap.add_argument('predicate', choices=['exit', 'window'])
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir=Path.home() / 'AppData/Local/hermes/cache/scratch') as tmp:
        run(args.viewer.resolve(strict=True), args.predicate, tmp)
