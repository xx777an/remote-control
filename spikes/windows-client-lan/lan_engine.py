"""Own the isolated Windows capture and input process tree for one lease."""
import asyncio
import urllib.request
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time


class EngineError(RuntimeError):
    pass


class _MouseInput(c.Structure):
    _fields_ = [('dx', c.c_long), ('dy', c.c_long), ('mouseData', w.DWORD),
                ('flags', w.DWORD), ('time', w.DWORD), ('extra', c.c_void_p)]


class _Input(c.Structure):
    _fields_ = [('type', w.DWORD), ('mi', _MouseInput)]


ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002


def wake_host_display():
    """Dismiss a running screensaver / wake the display before capture starts.

    Facts: SC_MONITORPOWER alone is not enough and DuplicateOutput keeps failing with
    0x80070005; a relative SendInput move resets GetLastInputInfo and lets DDA attach.
    When a screensaver is active the input desktop is "Screen-saver", not "Default":
    SendInput from a thread attached to Default does not reach it, so attach the
    calling thread to the current input desktop around SendInput and restore after.
    """
    old = None
    hd = None
    switched = False
    try:
        u = c.WinDLL('user32', use_last_error=True)
        k = c.WinDLL('kernel32', use_last_error=True)
        u.OpenInputDesktop.restype = w.HANDLE
        u.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        u.SetThreadDesktop.argtypes = [w.HANDLE]
        u.GetThreadDesktop.restype = w.HANDLE
        u.GetThreadDesktop.argtypes = [w.DWORD]
        u.CloseDesktop.argtypes = [w.HANDLE]
        u.SendInput.argtypes = [w.UINT, c.POINTER(_Input), c.c_int]
        u.SendInput.restype = w.UINT
        old = u.GetThreadDesktop(k.GetCurrentThreadId())
        hd = u.OpenInputDesktop(0, False, 0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010)
        if hd:
            try:
                switched = bool(u.SetThreadDesktop(hd))
            except Exception:
                switched = False
        items = (_Input * 2)()
        for i, (dx, dy) in enumerate(((4, 0), (-4, 0))):
            items[i].type = 0
            items[i].mi = _MouseInput(dx, dy, 0, 0x0001, 0, None)
        sent = u.SendInput(2, items, c.sizeof(_Input))
        try:
            u.PostMessageW(w.HWND(0xffff), 0x0112, 0xF170, w.LPARAM(0xFFFFFFFF))
        except Exception:
            pass
        k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        if switched:
            time.sleep(0.15)
        return int(sent)
    except Exception:
        return 0
    finally:
        try:
            if switched and old:
                u.SetThreadDesktop(old)
        except Exception:
            pass
        try:
            if hd:
                u.CloseDesktop(hd)
        except Exception:
            pass


class BasicLimits(c.Structure):
    _fields_ = [('process_time', c.c_int64), ('job_time', c.c_int64), ('flags', w.DWORD),
                ('min_ws', c.c_size_t), ('max_ws', c.c_size_t), ('active', w.DWORD),
                ('affinity', c.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]


class ExtendedLimits(c.Structure):
    _fields_ = [('basic', BasicLimits), ('io', c.c_uint64 * 6), ('memory', c.c_size_t * 4)]


class Job:
    def __init__(self):
        k = self.api = c.WinDLL('kernel32', use_last_error=True)
        for name, args, result in (
            ('CreateJobObjectW', [c.c_void_p, w.LPCWSTR], w.HANDLE),
            ('SetInformationJobObject', [w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
            ('AssignProcessToJobObject', [w.HANDLE, w.HANDLE], w.BOOL),
            ('CloseHandle', [w.HANDLE], w.BOOL),
        ):
            f = getattr(k, name)
            f.argtypes, f.restype = args, result
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise c.WinError(c.get_last_error())
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(self.handle, 9, c.byref(limits), c.sizeof(limits)):
            error = c.WinError(c.get_last_error())
            self.close()
            raise error

    def assign(self, proc):
        if not self.api.AssignProcessToJobObject(self.handle, int(proc._handle)):
            raise c.WinError(c.get_last_error())

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


BOOT = ('import os,runpy,sys; '
        'sys.exit(2) if sys.stdin.buffer.read(1)!=b"1" else None; '
        'sys.argv=sys.argv[1:]; sys.path.insert(0,os.path.dirname(sys.argv[0])); '
        'runpy.run_path(sys.argv[0],run_name="__main__")')
FILES = ('native_stream.py', 'input_server.py', 'input_supervisor.py', 'warm_route.py', 'warm_cursor.py',
         'capture_pool.py', 'warm_input.py', 'codec_fallback.py', 'vdd_ctl.py',
         'display_scale.py', 'display_topology.py', 'rtc_gamepad.py', 'ViGEmClient.dll')


def reserve_three():
    from contextlib import ExitStack
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        return tuple(s.getsockname()[1] for s in sockets)


class ManagedEngine:
    def __init__(self, tools, encoder, *, scratch_dir=None, seconds=43200, udp_port=0, udp_token='', fps=144, kbps=8000):
        self.tools, self.encoder = Path(tools).resolve(), Path(encoder).resolve()
        self.fps, self.kbps = int(fps), int(kbps)
        self.scratch_dir, self.seconds = scratch_dir, seconds
        self.udp_port, self.udp_token = int(udp_port or 0), udp_token or ''
        # Headless SYSTEM host has no WGC/duplication on Winlogon; use vplenc's GDI path.
        self.capture_mode = 'gdi' if os.environ.get('RTC_HEADLESS_GDI') == '1' else ''
        self.job = self.workspace = self.temp = None
        self.workers = []
        self.input_restarts = 0
        self.http = None
        self._awake_stop = None
        self._awake_thread = None

    def _spawn(self, tool, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('S32_', 'RTC_', 'PYTHON'))}
        # Do not composite the host pointer into the video: the viewer draws the single
        # pointer itself (host shape, local position, scaled with the picture). With both
        # sources on, a scaled display showed two arrows of different sizes.
        host_pointer = '0' if os.environ.get('YUANKONG_HOST_POINTER') == '1' else '1'
        env.update(S32_CURSOR_LOOPBACK='1', S32_GAME_CQP='0', S32_NO_POINTER=host_pointer,
                   S32_IDLE_KEEPALIVE='1', S32_CBR_MAX_QPI='28')
        script = self.workspace / 'tools' / tool
        with (self.workspace / (tool + '.log')).open('wb') as log:
            p = subprocess.Popen([sys.executable, '-I', '-B', '-u', '-c', BOOT, str(script), *map(str, args)],
                                 cwd=self.workspace, env=env, stdin=subprocess.PIPE, stdout=log,
                                 stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        self.workers.append(p)
        with p.stdin:
            self.job.assign(p)
            p.stdin.write(b'1')

    async def start(self):
        if self.job is not None:
            raise EngineError('already running')
        try:
            wake_host_display()
            self._awake_stop = threading.Event()
            def awake():
                k = c.WinDLL('kernel32', use_last_error=True)
                k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
                while not self._awake_stop.wait(15):
                    k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
                k.SetThreadExecutionState(ES_CONTINUOUS)
            self._awake_thread = threading.Thread(target=awake, daemon=True)
            self._awake_thread.start()
            time.sleep(0.15)
            self.job = Job()
            self.temp = tempfile.TemporaryDirectory(prefix='rtc-lan-lease-', dir=self.scratch_dir or os.environ.get('TMPDIR'))
            root = self.workspace = Path(self.temp.name)
            for folder in ('tools', 'state', 'spikes/005-video/cpp/vplenc'):
                (root / folder).mkdir(parents=True)
            for name in FILES:
                shutil.copy2(self.tools / name, root / 'tools' / name)
            if not self.encoder.is_file():
                raise EngineError('trial encoder missing')
            # native_stream only publishes this file when switching outputs.
            # Input must have the initial selection before the first session.
            output = root / 'output'
            initial_output = 0
            output.write_text(str(initial_output), encoding='ascii')
            http, keys, cursor = reserve_three()
            # Both F8 modes need the host arrow bitmap; a DEFAULT marker has no pixels.
            udp_args = ['--udp-port', self.udp_port] if self.udp_port else []
            if self.udp_port and self.udp_token:
                udp_args += ['--udp-token', self.udp_token]
            capture_args = ['--capture-mode', self.capture_mode] if self.capture_mode else []
            self._spawn('native_stream.py', '--trial-warm-http', '--host', '127.0.0.1', '--port', http, '--cursor-port', cursor,
                        '--cursor-default', 0, *udp_args, *capture_args,
                        '--encoder', self.encoder, '--fps', self.fps, '--seconds', self.seconds, '--kbps', self.kbps,
                        '--idr-file', root / 'idr', '--pointer-file', root / 'pointer',
                        '--output', initial_output, '--output-file', output, '--log', root / 'encoder.log')
            self._spawn('input_supervisor.py', '--host', '127.0.0.1', '--port', keys, '--output-file', output,
                        '--trial-stop-file', root / 'input.stop')
            async with asyncio.timeout(8):
                while self.healthy():
                    if all(await asyncio.gather(*(self._listens(p) for p in (http, keys, cursor)))) and self.healthy():
                        self.http = http
                        return http, keys, cursor
                    await asyncio.sleep(.05)
            failed = [(p.pid, p.returncode) for p in self.workers if p.poll() is not None]
            logs = {f.name: f.read_bytes()[-2000:].decode(errors='replace')
                    for f in root.glob('*.log')}
            raise EngineError(f'isolated worker exited: {failed}; {logs}')
        except (OSError, TimeoutError) as error:
            self.close()
            raise EngineError('isolated engine startup failed') from error
        except BaseException:
            self.close()
            raise

    @staticmethod
    async def _listens(port):
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', port), .3)
            writer.close()
            await writer.wait_closed()
            return True
        except (OSError, TimeoutError):
            return False

    async def recover_input(self):
        # Only an existing lease can replace its dead input worker. Never restart capture.
        if (not self.job or len(self.workers) != 2 or self.workers[0].poll() is not None
                or self.workers[1].poll() is None or self.input_restarts >= 3):
            return None
        self.input_restarts += 1
        ready = self.workspace / ('input.ready.%d' % self.input_restarts)
        self.workers.pop().wait()
        try:
            self._spawn('input_supervisor.py', '--host', '127.0.0.1', '--port', 0,
                        '--output-file', self.workspace / 'output', '--trial-stop-file', self.workspace / 'input.stop',
                        '--trial-ready-file', ready)
            async with asyncio.timeout(4):
                while self.healthy():
                    if ready.is_file():
                        port = int(ready.read_text(encoding='ascii'))
                        if 0 < port < 65536 and await self._listens(port) and self.healthy():
                            return port
                    await asyncio.sleep(.05)
        except (OSError, ValueError, TimeoutError):
            pass
        return None

    def healthy(self):
        return bool(self.workers) and all(p.poll() is None for p in self.workers)

    def restore_display(self):
        """Put the session's temporary display layout back without stopping capture.
        Used when the engine is kept warm between two controller sessions."""
        if self.http is not None and self.workers and self.workers[0].poll() is None:
            try:
                with urllib.request.urlopen('http://127.0.0.1:%d/display-restore' % self.http, timeout=2) as r:
                    r.read()
            except Exception:
                pass

    def close(self):
        if self._awake_stop is not None:
            self._awake_stop.set()
            self._awake_stop = None
        if self._awake_thread is not None:
            self._awake_thread.join(timeout=0.5)
            self._awake_thread = None
        self.restore_display()
        self.http = None
        if self.job is not None:
            try:
                if len(self.workers) == 2 and self.workers[1].poll() is None:
                    (self.workspace / 'input.stop').touch()
                    self.workers[1].wait(timeout=1.5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                self.job.close()
                self.job = None
        for p in self.workers:
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
        self.workers.clear()
        if self.temp is not None:
            # Job termination can still be completing for the encoder child.
            # Retry the actual removal, not TemporaryDirectory.cleanup() after
            # it has detached its finalizer on a failed first attempt.
            deadline = time.monotonic() + 2
            while self.workspace.exists():
                try:
                    shutil.rmtree(self.workspace)
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.05)
            self.temp.cleanup()
            self.temp = None
