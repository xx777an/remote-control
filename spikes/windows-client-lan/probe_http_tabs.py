"""Run actual native title tabs against the isolated managed capture engine."""
import asyncio
import ctypes as c
import json
import os
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from lan_engine import ManagedEngine
from probe_engine import ROOT, TOOLS
from probe_warm_http import call

sys.path.insert(0, str(TOOLS))
from check_display_tabs import U, msg, root_windows, wait


def run(port, folder):
    exe = ROOT / 'spikes/windows-client-lan/out/viewer-warm/ffdec_client.exe'
    log = folder / 'viewer.log'
    with log.open('wb') as sink:
        p = subprocess.Popen([str(exe), '--control', f'127.0.0.1:{port}', '--url',
                              f'http://127.0.0.1:{port}/live', '--w', '740', '--h', '540',
                              '--json', str(folder / 'viewer.json'), '--seconds', '20'],
                             cwd=exe.parent, stdout=sink, stderr=sink)
        try:
            hwnd = wait(lambda: next((h for h,pid in root_windows() if pid == p.pid), None), 8)
            def visible_tab():
                bar = U.FindWindowExW(hwnd, None, 'RTCDisplayTabs', None)
                return bar if bar and U.IsWindowVisible(bar) else None

            bar = wait(visible_tab, 6)
            U.GetDpiForWindow.argtypes = [c.c_void_p]
            dpi = U.GetDpiForWindow(hwnd) or 96
            x = (104 + 154 + 40) * dpi // 96
            msg(bar, 0x201, x, 12)
            msg(bar, 0x202, x, 12)
            assert wait(lambda: json.loads(call(port, '/outputs'))['current'] == 1, 5)
            assert wait(lambda: 'decoder flushed, waiting for a keyframe' in log.read_text(encoding='utf8', errors='replace'), 6)
            time.sleep(2)
            others = {pid for _, pid in root_windows()}
            msg(bar, 0x201, x, 12)
            msg(bar, 0x200, x, 160)
            msg(bar, 0x202, x, 160)
            detached = wait(lambda: next((h for h, pid in root_windows() if pid not in others), None), 8)
            assert U.IsWindowVisible(detached) and U.IsWindowVisible(hwnd)
            assert json.loads(call(port, '/outputs'))['current'] == 0
            child_report = folder / 'viewer.json.display-1.json'
            assert wait(lambda: log.read_text(encoding='utf8', errors='replace').count('decoder flushed, waiting for a keyframe') >= 2, 6)
            time.sleep(2)
            U.PostMessageW(detached, 0x10, 0, 0)
            assert wait(child_report.is_file, 10)
            child = json.loads(child_report.read_text())
            assert child['video'] == [1920, 1080] and child['presented'] > 0, child
            U.PostMessageW(hwnd, 0x10, 0, 0)
            assert p.wait(timeout=12) == 0
            result = json.loads((folder / 'viewer.json').read_text())
            assert result['decode_mode'] == 'd3d11' and result['presented'] > 0 and result['video'] == [1366, 768], result
            print('HTTP_DETACHED_WINDOWS', result['video'], child['video'], flush=True)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
            if sys.exc_info()[0] is not None:
                print(log.read_text(encoding='utf8', errors='replace')[-4000:], flush=True)


async def main():
    engine = ManagedEngine(TOOLS, ROOT / 'spikes/windows-client-lan/out/vplenc-trial.exe', seconds=45)
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
        try:
            http, keys, _ = await engine.start()
            def concurrent_input():
                # No key injection: prove the second window's socket is serviced while the first stays open.
                with socket.create_connection(('127.0.0.1', keys), timeout=2) as first:
                    first.sendall(b'n' + bytes([10]))
                    with socket.create_connection(('127.0.0.1', keys), timeout=2) as second:
                        second_id = second.getsockname()[1]
                        second.sendall(b'o 1' + bytes([10]) + b'n' + bytes([10]))
                    logfile = engine.workspace / 'input_server.py.log'
                    try:
                        assert wait(lambda: f"client gone ('127.0.0.1', {second_id})" in logfile.read_text(errors='replace'), 4)
                    except RuntimeError:
                        print(logfile.read_text(errors='replace'), flush=True)
                        raise
            await asyncio.to_thread(concurrent_input)
            await asyncio.to_thread(run, http, Path(tmp))
        finally:
            engine.close()


if __name__ == '__main__':
    asyncio.run(main())
