"""Session-scoped ownership of independent display encoder workers."""
import threading
import time


class CapturePool:
    def __init__(self, enumerate_outputs, start_worker, *, clock=time.monotonic, lease=6):
        if lease <= 0:
            raise ValueError('lease must be positive')
        self.enumerate_outputs = enumerate_outputs
        self.start_worker = start_worker
        self.clock = clock
        self.lease = lease
        self._lock = threading.RLock()
        self._workers = {}
        self._viewers = {}
        self._pinned = False
        self._last_respawn = {}

    @property
    def outputs(self):
        with self._lock:
            return tuple(self._workers)

    def select(self, output):
        with self._lock:
            return self._workers[output]

    def ensure(self, outputs):
        """Spawn workers for displays discovered after the session started (virtual screens),
        and bring back a worker whose encoder exited (display topology change / access lost)."""
        with self._lock:
            now = self.clock()
            for output in tuple(dict.fromkeys(outputs)):
                worker = self._workers.get(output)
                dead = False
                if worker is not None:
                    # A worker whose encoder exits with the resize code is still alive: its
                    # pump thread relaunches the encoder in place. Only a worker whose pump
                    # thread has finished is dead and needs a fresh Worker/Feed.
                    thread = getattr(worker, 'thread', None)
                    if thread is not None and not thread.is_alive():
                        dead = True
                if worker is None:
                    self._workers[output] = self.start_worker(output)
                elif dead:
                    if now - self._last_respawn.get(output, -1e9) < 3.0:
                        continue
                    try:
                        worker.close()
                    except Exception:
                        pass
                    self._last_respawn[output] = now
                    self._workers[output] = self.start_worker(output)
            desired = set(dict.fromkeys(outputs))
            stale = [output for output in tuple(self._workers) if output not in desired]
            for output in stale:
                worker = self._workers.pop(output, None)
                if worker is not None:
                    try:
                        worker.close()
                    except Exception:
                        pass

    def drop(self, output):
        """Stop and remove the worker for one display (e.g. before removing a virtual display)."""
        with self._lock:
            worker = self._workers.pop(output, None)
        if worker is not None:
            try:
                worker.close()
            except Exception:
                pass
        return worker is not None

    def renew(self, viewer):
        with self._lock:
            now = self.clock()
            self._expire_at(now)
            self._ensure_workers()
            self._viewers[viewer] = self.clock() + self.lease

    def _ensure_workers(self):
        if self._workers:
            return
        try:
            outputs = tuple(dict.fromkeys(self.enumerate_outputs()))
            if not outputs:
                raise RuntimeError('no active display outputs')
            for output in outputs:
                self._workers[output] = self.start_worker(output)
        except Exception:
            self._close_workers()
            raise

    def pin(self):
        with self._lock:
            self._ensure_workers()
            self._pinned = True

    def _expire_at(self, now):
        self._viewers = {key: deadline for key, deadline in self._viewers.items()
                         if now < deadline}
        if not self._viewers and not self._pinned:
            self._close_workers()

    def expire(self):
        with self._lock:
            self._expire_at(self.clock())

    def disconnect(self, viewer):
        with self._lock:
            self._viewers.pop(viewer, None)
            self._expire_at(self.clock())

    def close(self):
        with self._lock:
            self._pinned = False
            self._viewers.clear()
            self._close_workers()

    def _close_workers(self):
        error = None
        for output, worker in tuple(self._workers.items()):
            try:
                worker.close()
            except Exception as exc:
                error = error or exc
            else:
                self._workers.pop(output)
        if error:
            raise error
