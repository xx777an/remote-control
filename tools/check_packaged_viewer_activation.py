"""Check the archived native viewer against three staged loopback sockets (Windows).

The fixture substitutes for the broker's park/release boundary, not the viewer.
The exact packaged .NET predicate must approve a PID-owned responsive HWND
before the fixture returns any bytes. No desktop input or capture.
"""
import argparse
from contextlib import ExitStack, contextmanager, suppress
import ctypes as c
from ctypes import wintypes as w
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import struct
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import zipfile

from check_lan_cursor_pixels import bind, check, launch, owned_window, private_control, require, u
from check_rtc_foreground_desktop import inspect

# Invoke the exact predicate from the bundled assembly. The helper does not run
# the WinForms entry point, start a backend, or mutate the packaged viewer.
READINESS = r'''
using System;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
class Probe {
    static int Main(string[] args) {
        const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Instance;
        Type type = Assembly.LoadFrom(args[0]).GetType("TrialProcess", true);
        object trial = type.GetConstructor(flags, null,
            new[] { typeof(string), typeof(string), typeof(string), typeof(string) }, null)
            .Invoke(new object[] { args[0], args[0], args[0], args[1] });
        using (var viewer = Process.GetProcessById(Int32.Parse(args[2]))) {
            type.GetField("viewer", flags).SetValue(trial, viewer);
            var ready = type.GetProperty("ViewerReady", flags);
            var watch = Stopwatch.StartNew();
            IntPtr seenMain = IntPtr.Zero;
            while (watch.ElapsedMilliseconds < 12500 && !viewer.HasExited) {
                if ((bool)ready.GetValue(trial, null)) {
                    Console.WriteLine("READY");
                    return 0;
                }
                if (viewer.MainWindowHandle != IntPtr.Zero) seenMain = viewer.MainWindowHandle;
                Thread.Sleep(20);
            }
            Console.WriteLine("NOT_READY seen_main_hwnd=0x" + seenMain.ToInt64().ToString("x"));
        }
        return 2;
    }
}
'''


class StagedSockets:
    def __init__(self, frame):
        self.packet = struct.pack('<IQ', len(frame), 90000) + frame
        self.release, self.stop = Event(), Event()
        self.live_request, self.delivered = Event(), Event()
        self.early_control, self.display_metadata = Event(), Event()
        self.aux_connected = [Event(), Event()]
        self.ports = []

    def active(self):
        while not self.stop.is_set():
            if self.release.wait(0.02):
                return not self.stop.is_set()
        return False

    @contextmanager
    def serve(self):
        fixture = self

        class HTTP(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                route = self.path.partition('?')[0]
                if route == '/live':
                    fixture.live_request.set()
                elif not fixture.release.is_set():
                    fixture.early_control.set()
                if not fixture.active():
                    return  # not even response headers before activation
                body = {'/live': fixture.packet, '/display-tabs': b'0 0',
                        '/pointer': b'OK', '/idr': b'OK'}.get(route, b'')
                with suppress(OSError):
                    self.send_response(200 if body else 404)
                    # Keep the stream alive after one AU, until bounded cleanup.
                    self.send_header('Content-Length', str(len(body) + (route == '/live')))
                    self.end_headers()
                    self.wfile.write(body)
                    if route == '/live':
                        fixture.delivered.set()
                        fixture.stop.wait(24)
                    elif route == '/display-tabs':
                        fixture.display_metadata.set()

        class Aux(BaseRequestHandler):
            def handle(self):
                fixture.aux_connected[self.server.index].set()
                fixture.stop.wait(24)  # no cursor, no input consumer, no bytes sent

        threads = []
        with ExitStack() as stack:
            try:
                for index, (factory, handler) in enumerate(((ThreadingHTTPServer, HTTP),
                        (ThreadingTCPServer, Aux), (ThreadingTCPServer, Aux))):
                    server = stack.enter_context(factory(('127.0.0.1', 0), handler))
                    server.index = index - 1
                    server.daemon_threads = False
                    self.ports.append(server.server_address[1])
                    thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
                    thread.start()
                    threads.append((server, thread))
                yield self
            finally:
                self.stop.set()
                for server, thread in threads:
                    server.shutdown()
                    thread.join(2)
                    check(not thread.is_alive(), 'fixture listener thread remained live')
        check(all(server.socket.fileno() == -1 for server, _ in threads), 'fixture server socket remained open')
        self.closed_ports = {}
        for port in self.ports:
            with socket.socket() as sock:
                sock.settimeout(1)
                rc = sock.connect_ex(('127.0.0.1', port))
                check(rc != 0, f'fixture listener {port} still accepts connections')
                self.closed_ports[port] = rc


def text(path):
    return path.read_text(encoding='utf-8', errors='replace') if path.exists() else ''


def run_private(exe, args, root, env, label, timeout):
    log = root / f'{label}.log'
    with launch(exe, args, root, env, log) as (_, done):
        rc = done(timeout)
        check(rc == 0, f'{label} rc={rc}: {text(log)}')


def exercise(bundle, root, env, frame, *, control):
    label = 'active-control' if control else 'staged'
    fixture = StagedSockets(frame)
    viewer = bundle / 'viewer/ffdec_client.exe'
    log, stats_path = (root / f'{label}{suffix}' for suffix in ('.log', '.json'))
    readylog = root / f'{label}-ready.log'
    send = bind(u, 'SendMessageTimeoutW', c.c_ssize_t, w.HWND, w.UINT, w.WPARAM,
                w.LPARAM, w.UINT, w.UINT, c.POINTER(w.WPARAM))
    style = bind(u, 'GetWindowLongW', c.c_long, w.HWND, c.c_int)
    visible = bind(u, 'IsWindowVisible', w.BOOL, w.HWND)
    with fixture.serve():
        http, inputs, cursor = fixture.ports
        addr = f'127.0.0.1:{http}'
        # Same startup options as TrialProcess.StartViewer, plus its metrics option.
        args = ['--url', f'http://{addr}/live', '--control', addr, '--input', f'127.0.0.1:{inputs}',
                '--cursor-host', f'127.0.0.1:{cursor}', '--cursor-shape', 'host', '--cursor-mode', 'local',
                '--seconds', '900', '--json', str(stats_path)]
        start = time.monotonic()
        with launch(viewer, args, viewer.parent, env, log) as (pid, done), launch(
                root / 'ready.exe', [str(bundle / 'RemoteClientLanTrial.exe'), str(viewer), str(pid)],
                root, env, readylog) as (_, readiness_done):
            elapsed = lambda: round((time.monotonic() - start) * 1000)
            hwnd_ms, responsive_ms, ready_ms, release_ms, decoded_ms = (None,) * 5
            is_visible = None
            while elapsed() < (12000 if release_ms is None else release_ms + 8000) and done(0) is None:
                h = owned_window(pid)
                if h is not None:
                    if hwnd_ms is None:
                        hwnd_ms = elapsed()
                    if responsive_ms is None and style(h, -16) & 0x10000000:
                        result = w.WPARAM()
                        if send(h, 0, 0, 0, 3, 25, c.byref(result)):
                            responsive_ms = elapsed()
                            is_visible = bool(visible(h))
                if ready_ms is None and readiness_done(0) == 0:
                    check(text(readylog).strip() == 'READY', f'bad helper receipt: {text(readylog)}')
                    ready_ms = elapsed()
                if release_ms is None:
                    check(not fixture.delivered.is_set() and 'decode_mode=' not in text(log), 'ungated media')
                    # The diagnostic control deliberately releases after a short
                    # parked interval even if the UI predicate did not succeed.
                    if ((responsive_ms is not None and ready_ms is not None) or
                            (control and fixture.live_request.is_set() and elapsed() >= 1500)):
                        release_ms = elapsed()
                        fixture.release.set()
                if release_ms is not None and 'decode_mode=' in text(log):
                    if decoded_ms is None:
                        decoded_ms = elapsed()
                    if responsive_ms is not None and (ready_ms is not None or elapsed() - decoded_ms >= 600):
                        break
                time.sleep(0.02)
            check(fixture.live_request.is_set(), f'viewer did not reach parked /live: {text(log)}')
            end_ms, result = elapsed(), done(0)
            if not control and release_ms is None:
                check(not fixture.delivered.is_set(), 'unexpected fixture payload')
            if responsive_ms is not None and release_ms is not None and decoded_ms is not None:
                h = owned_window(pid)
                check(h is not None, 'owned viewer window disappeared before cleanup')
                post = bind(u, 'PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
                require(post(h, 0x10, 0, 0))  # WM_CLOSE to the owned private HWND only
                fixture.stop.set()
                result = done(5000)
                check(result == 0, f'viewer failed to exit after WM_CLOSE: rc={result}: {text(log)}')
            # The helper normally exits on READY or on viewer exit. Let it
            # finish before launch() falls back to terminating its process.
            helper_rc = readiness_done(5000)
            check(helper_rc in (0, 2), f'readiness helper rc={helper_rc}: {text(readylog)}')
            if not control and result is None and done(0) is None:
                fixture.stop.set()
                result = done(1500)
        stats = json.loads(text(stats_path)) if stats_path.exists() else {}
        result_object = dict(case=label, elapsed_ms=end_ms, hwnd_ms=hwnd_ms, wm_null_ms=responsive_ms,
                             is_window_visible=is_visible,
                             packaged_viewer_ready_ms=ready_ms, release_ms=release_ms,
                             first_decode_log_ms=decoded_ms, live_requested=fixture.live_request.is_set(),
                             early_control=fixture.early_control.is_set(), display_metadata=fixture.display_metadata.is_set(),
                             input_and_cursor_connected=[e.is_set() for e in fixture.aux_connected],
                             payload_delivered=fixture.delivered.is_set(), exit_code=result, helper_rc=helper_rc,
                             stats={k: stats.get(k) for k in ('video', 'decode_mode', 'decoded', 'presented')},
                             viewer_log=text(log).splitlines()[:20], ready_helper_log=text(readylog).strip())
    result_object['closed_ports'] = fixture.closed_ports
    print(json.dumps(result_object), flush=True)
    return (responsive_ms is not None and release_ms is not None and fixture.delivered.is_set()
            and (control or (not fixture.early_control.is_set() and fixture.display_metadata.is_set()
                             and ready_ms is not None and max(responsive_ms, ready_ms) <= release_ms))
            and stats.get('decoded', 0) > 0 and stats.get('video') == [640, 360]
            and stats.get('decode_mode') == 'd3d11' and result == 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--scratch', type=Path, default=os.environ.get('TMPDIR'))
    args = parser.parse_args()
    with args.archive.open('rb') as file:
        actual = hashlib.file_digest(file, 'sha256').hexdigest()
    check(actual == args.sha256, f'archive SHA-256 mismatch: {actual}')
    system = Path(os.environ['SystemRoot'])
    with TemporaryDirectory(prefix='viewer-activation-', dir=args.scratch.resolve(strict=True)) as tmp:
        root = Path(tmp)
        bundle = root / 'RemoteClientLanTrial'
        with zipfile.ZipFile(args.archive) as archive:
            names = [bundle.name + '/' + member for member in (
                'RemoteClientLanTrial.exe', 'features/ffmpeg.exe', 'viewer/ffdec_client.exe')]
            names.extend(n for n in archive.namelist() if n.startswith(bundle.name + '/viewer/')
                         and n.count('/') == 2 and n.endswith('.dll'))
            check(len(names) > 3 and len(names) == len(set(names)), 'invalid viewer dependency list')
            for name in names:
                dest = root.joinpath(*name.split('/'))
                check(dest.resolve().is_relative_to(bundle), 'invalid extraction path')
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as member, dest.open('xb') as file:
                    shutil.copyfileobj(member, file)
        viewer = bundle / 'viewer/ffdec_client.exe'
        with viewer.open('rb') as file:
            print(json.dumps(dict(archive_sha256=actual, viewer_sha256=hashlib.file_digest(file, 'sha256').hexdigest(),
                                  viewer_dlls=len(names) - 3, scratch=root.name)), flush=True)
        env = dict(SystemRoot=str(system), WINDIR=str(system), PATH=str(system / 'System32'),
                   TEMP=tmp, TMP=tmp, LOCALAPPDATA=tmp, APPDATA=tmp, USERPROFILE=tmp)
        (root / 'ready.cs').write_text(READINESS, encoding='ascii')
        csc = system / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        with private_control():
            desktop = inspect()
            check(desktop['input_desktop'] is None and not desktop['interactive_console'], 'private station only')
            print(json.dumps(desktop), flush=True)
            run_private(csc, ['/nologo', '/out:ready.exe', 'ready.cs'], root, env, 'compile', 10000)
            run_private(bundle / 'features/ffmpeg.exe', ['-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                'color=c=gray:s=640x360:r=1', '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264',
                '-threads', '1', '-g', '1', '-preset', 'ultrafast', '-tune', 'zerolatency', '-f', 'h264',
                'one.h264'], root, env, 'ffmpeg', 12000)
            frame = (root / 'one.h264').read_bytes()
            passed = exercise(bundle, root, env, frame, control=False)
            if not passed:
                check(exercise(bundle, root, env, frame, control=True), 'positive control failed')
    check(not root.exists(), 'fixture scratch directory remained')
    print(f'CLEAN scratch={root.name} listeners=closed children=reaped', flush=True)
    print('PASS staged HWND before bytes, then decode' if passed else
          'FAIL staged readiness/decode sequence; active decode control passed', flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
