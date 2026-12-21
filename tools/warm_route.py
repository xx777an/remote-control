"""Experimental warm per-display capture and selected-stream UDP routing."""
from pathlib import Path
import os
import secrets
import socket
import subprocess
import threading
import time

from capture_pool import CapturePool


def nudge_output(output, delay=0.0, hold=0.12):
    """Force one compositor update on a monitor so Desktop Duplication delivers a frame even
    when the desktop there is completely static (fresh virtual displays have no changes)."""
    def run():
        if delay > 0:
            time.sleep(delay)
        try:
            import ctypes
            from ctypes import wintypes as w
            from input_server import output_rect
            rect = output_rect(output)
            if not rect:
                return
            x, y = int(rect[0]) + 24, int(rect[1]) + 24
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
            kernel32.GetModuleHandleW.restype = w.HMODULE
            user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
            user32.CreateWindowExW.restype = w.HWND
            user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
            user32.DestroyWindow.argtypes = [w.HWND]
            user32.SetLayeredWindowAttributes.argtypes = [w.HWND, w.DWORD, w.BYTE, w.DWORD]
            hinst = kernel32.GetModuleHandleW(None)
            hwnd = user32.CreateWindowExW(0x08000000 | 0x80 | 0x80000, 'STATIC', '', 0x90000000,
                                          x, y, 8, 8, None, None, hinst, None)
            if not hwnd:
                return
            user32.SetLayeredWindowAttributes(hwnd, 0, 1, 2)
            user32.ShowWindow(hwnd, 4)
            time.sleep(hold)
            user32.DestroyWindow(hwnd)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


class DisplaySubscribers:
    def __init__(self, clock=time.monotonic, lease=6):
        self.clock, self.lease = clock, lease
        self.lock = threading.Lock()
        self.clients = {}

    def renew(self, addr, worker):
        with self.lock:
            now = self.clock()
            previous, deadline = self.clients.get(addr, (None, 0))
            self.clients[addr] = worker, now + self.lease
            return previous is not worker or deadline <= now

    def disconnect(self, addr):
        with self.lock:
            self.clients.pop(addr, None)

    def targets(self, worker):
        with self.lock:
            now = self.clock()
            self.clients = {a: (w, d) for a, (w, d) in self.clients.items() if d > now}
            return [a for a, (w, _) in self.clients.items() if w is worker]


class Worker:
    def __init__(self, backend, output):
        self.feed = backend.Feed(maxlen=24)
        self.idr = Path(backend.a.output_file).with_suffix(f'.output-{output}.idr')
        self.idr.write_text('0', encoding='ascii')
        self.counter = 0
        self.epoch = secrets.randbits(32)
        self.frame = 0
        self.fixed_lock = threading.Lock()
        cmd = backend.encoder_command(output) + ['--idr-file', str(self.idr.resolve())]
        self.cursor_port = None
        env = dict(os.environ)
        # VPL otherwise emits nothing on a completely static desktop; the viewer/relay
        # then sees an idle stream and the session looks frozen after the first frame.
        env.setdefault('S32_IDLE_KEEPALIVE', '1')
        # Intel VPL CBR rate control drifts coarse on a static desktop after ~1 min;
        # capping the P-frame QP restores sharp keyframes (fixed on the old VPL path).
        env.setdefault('S32_CBR_MAX_QPI', '28')
        if backend.a.cursor_port:
            with socket.socket() as port:
                port.bind(('127.0.0.1', 0))
                self.cursor_port = port.getsockname()[1]
            cmd += ['--cursor-port', str(self.cursor_port), '--cursor-default', str(backend.a.cursor_default)]
            env['S32_CURSOR_LOOPBACK'] = '1'
        self.pointer = None
        if backend.a.pointer_file:
            self.pointer = Path(backend.a.pointer_file).with_suffix(f'.output-{output}.pointer')
            self.set_pointer(False)
            cmd += ['--pointer-file', str(self.pointer.resolve())]
        self._closing = threading.Event()
        self._process_lock = threading.Lock()
        # Display-scale changes need the encoder stopped before Windows rebuilds DWM
        # and the DXGI output, then a fresh encoder afterwards. Keep the same Feed and
        # cursor port so an attached /live viewer stays connected through the pause.
        self._suspend_req = threading.Event()
        self._resume_gate = threading.Event()
        self._resume_gate.set()
        self._paused = threading.Event()
        resize = backend.a.trial_warm_http
        if resize:
            env['RTC_RESTART_ON_RESIZE'] = '1'
        def launch():
            args = list(cmd)
            if '--fps' in args:
                args[args.index('--fps') + 1] = str(int(backend.a.fps))
            if '--kbps' in args:
                try:
                    args[args.index('--kbps') + 1] = str(int(backend.a.kbps))
                except (ValueError, IndexError):
                    pass
            with open(f'{backend.logpath}.output-{output}', 'ab') as log:
                return subprocess.Popen(args, cwd=backend.VPL, stderr=subprocess.PIPE, stdout=log, env=env,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            self.process = launch()
            for _d in (0.5, 1.4, 2.3, 3.2):
                nudge_output(output, delay=_d)
        except BaseException:
            self.idr.unlink(missing_ok=True)
            if self.pointer:
                self.pointer.unlink(missing_ok=True)
            raise
        if resize:
            def run():
                offset = 0
                deadline = time.monotonic() + backend.a.seconds
                recent = []
                try:
                    while not self._closing.is_set():
                        # Park while a display-scale change is applied: never keep an
                        # encoder attached to the old DPI, and never launch a new one
                        # until the host has confirmed the new scale.
                        if self._suspend_req.is_set() or not self._resume_gate.is_set():
                            self._suspend_req.clear()
                            with self._process_lock:
                                p = self.process
                                if p is not None and p.poll() is None:
                                    try: p.terminate()
                                    except OSError: pass
                            if p is not None:
                                try: p.wait(timeout=3)
                                except Exception:
                                    try: p.kill(); p.wait(timeout=2)
                                    except Exception: pass
                                try:
                                    if p.stderr: p.stderr.close()
                                except Exception:
                                    pass
                            self._paused.set()
                            try:
                                while not self._resume_gate.wait(0.05):
                                    if self._closing.is_set(): break
                            finally:
                                self._paused.clear()
                            if self._closing.is_set(): break
                            with self.feed.cond:
                                if self.feed.aus: offset = self.feed.aus[-1][1] + 1
                                self.feed.aus.clear()
                                self.feed.params = b''
                            recent.clear()
                            with self._process_lock:
                                if self._closing.is_set(): break
                                if '--seconds' in cmd:
                                    cmd[cmd.index('--seconds') + 1] = str(max(1, int(deadline - time.monotonic())))
                                self.process = launch()
                            for _d in (0.15, 0.8, 1.8, 2.8):
                                nudge_output(output, delay=_d)
                            continue
                        child = self.process
                        start_idx = self.feed.next_idx
                        starved = [False]
                        def no_first_packet():
                            # A driver can open successfully and never deliver a picture.
                            with self.feed.cond: empty = not self.feed.aus
                            if empty and child.poll() is None:
                                starved[0] = True
                                child.kill()
                        watchdog = threading.Timer(5.0, no_first_packet)
                        watchdog.start()
                        try: backend.pump(child, self.feed, finish=False, pts_offset=offset)
                        finally: watchdog.cancel(); watchdog.join()
                        rc = child.wait()
                        child.stderr.close()
                        if self._suspend_req.is_set() or not self._resume_gate.is_set():
                            continue   # top of loop parks the worker; not a capture failure
                        # rc 73 = capture-size transition, rc 4 = transient capture error
                        # (display topology change / access lost). The combined encoder can
                        # also exit rc 3 when DXGI rejects AcquireNextFrame right after a
                        # topology change; if it had already produced frames that is still a
                        # capture failure, not a codec failure: restart the hardware encoder
                        # in place and keep the same Worker, cursor port and Feed. A watchdog
                        # kill for no first frame is retried too instead of falling back to
                        # the slow software encoder (which also has no cursor channel).
                        produced = self.feed.next_idx > start_idx
                        # rc 3 = DXGI access lost (new virtual display / topology change).
                        # It can happen before the very first frame, so retry hardware
                        # even when produced is false; falling back here left the virtual
                        # display on an unkeyframed software stream that no viewer could
                        # switch to.
                        transient = rc in (73, 4, 3) or starved[0] or (rc not in (0,) and produced)
                        now = time.monotonic()
                        recent = [when for when in recent if now - when < 20]
                        exhausted = len(recent) >= 15 or now >= deadline
                        if (not transient or exhausted) and rc != 0 and not self._closing.is_set():
                            from codec_fallback import run as recover_video
                            with self.feed.cond:
                                if self.feed.aus: offset = self.feed.aus[-1][1] + 1
                            with open(f'{backend.logpath}.output-{output}', 'ab') as log:
                                recover_video(self, backend, output, offset, deadline, log)
                        if not transient or exhausted or self._closing.wait(0.2 if rc == 73 else 0.35):
                            break
                        recent.append(now)
                        with self.feed.cond:
                            if self.feed.aus:
                                offset = self.feed.aus[-1][1] + 1
                            self.feed.aus.clear()
                            self.feed.params = b''  # no old SPS/PPS on the new IDR
                        with self._process_lock:
                            if self._closing.is_set():
                                break
                            if '--seconds' in cmd:
                                cmd[cmd.index('--seconds') + 1] = str(max(1, int(deadline - now)))
                            self.process = launch()
                            for _d in (0.35, 1.2, 2.0, 2.8):
                                nudge_output(output, delay=_d)
                finally:
                    self.feed.finish()
        else:
            def run():
                backend.pump(self.process, self.feed)
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def suspend(self, timeout=3.0):
        """Stop the encoder and wait until the worker is parked (feed stays open)."""
        self._resume_gate.clear()
        self._suspend_req.set()
        with self._process_lock:
            p = getattr(self, 'process', None)
            if p is not None and p.poll() is None:
                try: p.terminate()
                except OSError: pass
        return self._paused.wait(timeout)

    def resume(self):
        self._resume_gate.set()

    def set_pointer(self, on):
        if not self.pointer:
            return False
        self.pointer.write_text('1' if on else '0', encoding='ascii')
        return True

    def close(self):
        self._closing.set()
        self._resume_gate.set()
        with self._process_lock:
            if self.process.poll() is None:
                self.process.terminate()
        self.process.wait(timeout=3)
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            raise RuntimeError('warm encoder pipe not drained')
        if self.process.stderr: self.process.stderr.close()
        self.idr.unlink(missing_ok=True)
        if self.pointer:
            self.pointer.unlink(missing_ok=True)


class WarmRoute:
    def __init__(self, backend):
        self.b = backend
        self.lock = threading.RLock()
        self.selected = None
        self.selected_output = None
        self.last_pts = None
        self.fixed = DisplaySubscribers()
        self.pool = CapturePool(self.outputs, self.spawn)

    def outputs(self):
        from input_server import output_rect
        count = self.b.output_count()
        found = []
        for i in range(64):
            if output_rect(i):
                found.append(i)
                if len(found) == count:
                    return found
        raise RuntimeError('not all active displays are available on the current DXGI adapter')

    def ensure_outputs(self):
        """Re-enumerate displays and start workers for any that appeared mid-session."""
        try:
            current = self.outputs()
        except Exception:
            return self.pool.outputs
        with self.lock:
            missing = [o for o in current if o not in self.pool.outputs]
            try:
                self.pool.ensure(current)
                if missing:
                    print('warm outputs: started workers for %r' % (missing,), flush=True)
            except Exception as exc:
                print('warm outputs refresh failed: %s' % exc, flush=True)
            # If the selected display's worker was replaced, follow the replacement so
            # keyframe requests and the UDP publisher keep pointing at the live encoder.
            idx = self.selected_output
            if self.selected is not None and idx in self.pool.outputs and self.pool.select(idx) is not self.selected:
                try:
                    self.select(idx)
                except Exception as exc:
                    print('warm outputs: reselect %r failed: %s' % (idx, exc), flush=True)
            return self.pool.outputs

    def spawn(self, output):
        worker = Worker(self.b, output)

        def publish(pts, au):
            with self.lock:
                if self.selected is not worker:
                    return
                if self.last_pts is None:
                    if not self.b.au_is_idr(au):
                        return
                elif pts <= self.last_pts:
                    return
                self.b.udp_publish(pts, au)
                self.last_pts = pts

        def publish_fixed(pts, au):
            with worker.fixed_lock:
                targets = self.fixed.targets(worker)
                if targets:
                    self.send_fixed(worker, targets, worker.feed.next_idx, pts, au)

        if self.b.a.udp_port:
            with worker.feed.cond:
                worker.feed.listeners.append(publish)
                worker.feed.listeners.append(publish_fixed)
        return worker

    def send_fixed(self, worker, targets, fid, pts, au):
        if self.b.au_is_idr(au) and worker.feed.params:
            au = worker.feed.params + au
        wire = self.b.udp_fixed(targets, worker.epoch, fid & 0xffffffff, pts, au)
        if wire is not None:
            self.b.udp_cache_put(worker.epoch, fid & 0xffffffff, pts, wire)
        worker.frame += 1

    def prime_fixed(self, worker, addr):
        with worker.feed.cond:
            recent = list(worker.feed.aus)
        start = next((i for i in range(len(recent) - 1, -1, -1)
                      if self.b.au_is_idr(recent[i][2])), None)
        if start is not None:
            for idx, pts, au in recent[start:]:
                self.send_fixed(worker, [addr], idx + 1, pts, au)

    def status(self):
        result = {}
        for i in self.pool.outputs:
            w = self.pool.select(i)
            with w.feed.cond:
                result[i] = {'pid': w.process.pid, 'frames': w.feed.next_idx, 'cursor': w.cursor_port,
                             'running': w.process.poll() is None, 'sent_fixed': w.frame,
                             'fixed_viewers': len(self.fixed.targets(w)), 'idr': w.counter}
        return result

    def cursor_port(self, index=None):
        if index is not None:
            try:
                return self.pool.select(index).cursor_port
            except KeyError:
                return None
        with self.lock:
            return self.selected.cursor_port if self.selected is not None else None

    def pointer(self, on, index=None):
        if index is None:
            if self.selected is not None:
                self.selected.set_pointer(on)
            return self.b.write_pointer(on)
        try:
            return self.pool.select(index).set_pointer(on)
        except KeyError:
            return False

    def select(self, index):
        try:
            worker = self.pool.select(index)
        except KeyError as exc:
            raise RuntimeError('no warm worker for requested display') from exc
        if worker.process.poll() is not None:
            raise RuntimeError('requested encoder is not running')
        b = self.b
        with self.lock:
            path = Path(b.a.output_file)
            tmp = path.with_suffix(path.suffix + '.switch')
            tmp.write_text(str(index), encoding='ascii')
            try:
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
            b.a.output = index
            b.feed = worker.feed
            b.EPOCH = (b.EPOCH + 1) & 0xffffffff
            b._udp_frame = 0
            with b.udp_lock:
                b.udp_need_params.update(b.udp_clients)
                b.udp_params_left.clear()
            self.selected = worker
            self.selected_output = index
            self.last_pts = None
            worker.set_pointer(b.state.get('pointer') == 1)
            # Ask the newly selected display for an IDR right away: without it the window sat on
            # the previous display's last frame until the encoder's next natural keyframe.
            self.request_idr(worker)
            nudge_output(index, delay=0.15)
            if not b.a.udp_port:
                return
            with worker.feed.cond:
                recent = list(worker.feed.aus)
            for i in range(len(recent) - 1, -1, -1):
                if b.au_is_idr(recent[i][2]):
                    for _, pts, au in recent[i:]:
                        b.udp_publish(pts, au)
                        self.last_pts = pts
                    break
            self.request_idr()

    def workers_snapshot(self):
        try:
            return [self.pool.select(i) for i in self.pool.outputs]
        except KeyError:
            return []

    def suspend_all(self, timeout=3.0):
        result = []
        for w in self.workers_snapshot():
            try:
                result.append((w, w.suspend(timeout)))
            except Exception as exc:
                print('warm suspend worker failed: %s' % exc, flush=True)
                result.append((w, False))
        return result

    def resume_all(self, workers=None, with_idr=False):
        if workers is None:
            workers = self.workers_snapshot()
        for w in workers:
            try:
                w.resume()
            except Exception:
                pass
        if with_idr:
            def late():
                time.sleep(0.6)
                for w in workers:
                    try:
                        if w.process.poll() is None:
                            self.request_idr(w)
                    except Exception:
                        pass
            threading.Thread(target=late, daemon=True).start()

    def request_idr(self, worker=None):
        with self.lock:
            w = self.selected if worker is None else worker
            if w is None or w.process.poll() is not None:
                return False
            w.counter += 1
            w.idr.write_text(str(w.counter), encoding='ascii')
            self.b.state['idr_requests'] = self.b.state.get('idr_requests', 0) + 1
            return True

    def expire(self):
        self.pool.expire()
        self.clear_idle()

    def clear_idle(self):
        if not self.pool.outputs:
            with self.lock, self.b.udp_lock:
                self.selected = None
                self.b.udp_clients.clear()
                self.b.udp_need_params.clear()
                self.b.udp_params_left.clear()

    def datagram(self, data, addr):
        b = self.b
        if data == b'BYE':
            self.fixed.disconnect(addr)
            with b.udp_lock:
                b.udp_clients.pop(addr, None)
                b.udp_need_params.discard(addr)
                b.udp_params_left.pop(addr, None)
            self.pool.disconnect(addr)
            self.clear_idle()
        elif data.startswith((b'HELLO ', b'REQIDR ')):
            cmd, _, raw = data.partition(b' ')
            if not raw.isdigit() or len(raw) > 2:
                return
            index = int(raw)
            self.expire()
            if index not in (self.pool.outputs or self.outputs()):
                return
            self.pool.renew(addr)
            try:
                worker = self.pool.select(index)
            except KeyError:
                self.pool.disconnect(addr)
                return
            with b.udp_lock:
                b.udp_clients.pop(addr, None)
                b.udp_need_params.discard(addr)
                b.udp_params_left.pop(addr, None)
            with worker.fixed_lock:
                fresh = self.fixed.renew(addr, worker)
                if fresh:
                    self.prime_fixed(worker, addr)
            if fresh or cmd == b'REQIDR':
                self.request_idr(worker)
        elif data == b'HELLO' or data == b'REQIDR':
            self.fixed.disconnect(addr)
            self.expire()
            self.pool.renew(addr)
            with b.udp_lock:
                fresh = addr not in b.udp_clients
                b.udp_clients[addr] = time.time()
                if fresh:
                    b.udp_need_params.add(addr)
            outputs = self.pool.outputs
            index = b.a.output if b.a.output in outputs else outputs[0]
            if self.selected is not self.pool.select(index):
                self.select(index)
            elif fresh or data == b'REQIDR':
                self.request_idr()
