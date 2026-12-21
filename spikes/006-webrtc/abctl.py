"""Adaptive bitrate controller for the S32 pipeline.

Signal: how long a blocking write to the client socket takes. In an HTTP-pull
transport the socket buffer is the queue, so write stalls are the congestion
signal we actually have available at the host (no RTCP, no client feedback).

Rules (AIMD with a multiplicative cut, gradual rise):
  ewma > 40 ms  -> x0.70   (queue is building fast; drop hard)
  ewma > 15 ms  -> x0.85   (mild congestion)
  ewma <  6 ms  -> x1.05   (idle link; probe upward)
Floor / ceiling keep the encoder in a sane range; every change is quantised to
5% so we do not rewrite the control file on noise (each write costs an encoder
reset, i.e. a forced keyframe).
"""
import os
import time


class ABR:
    def __init__(self, path, start_kbps, floor=2500, ceil=25000, alpha=0.25):
        self.path = str(path)
        self.kbps = int(start_kbps)
        self.floor = int(floor)
        self.ceil = max(int(ceil), int(start_kbps))
        self.alpha = alpha
        self.ewma = 0.0
        self.last_ms = 0.0
        self.changes = []
        self.bytes = 0
        self.t0 = time.perf_counter()
        self.last_change = 0.0
        self._write(self.kbps)

    def _write(self, v):
        v = int(v)
        self.kbps = v
        tmp = self.path + '.tmp'
        with open(tmp, 'w') as f:
            f.write(str(v))
        os.replace(tmp, self.path)
        self.changes.append((round(time.perf_counter() - self.t0, 2), v))
        self.last_change = time.perf_counter()

    def report_write(self, ms, nbytes=0):
        """Feed one blocking-write duration in milliseconds."""
        self.last_ms = ms
        self.bytes += nbytes
        self.ewma = ms if self.ewma == 0.0 else (1 - self.alpha) * self.ewma + self.alpha * ms

    def tick(self):
        """Apply one control step; call about every 0.3-0.5 s of traffic."""
        e = self.ewma
        target = self.kbps
        if e > 40:
            target = self.kbps * 0.70
        elif e > 15:
            target = self.kbps * 0.85
        elif e < 6:
            target = self.kbps * 1.05
        target = max(self.floor, min(self.ceil, target))
        at_limit = target >= self.ceil or target <= self.floor
        if (at_limit and target != self.kbps) or abs(target - self.kbps) / self.kbps >= 0.04:
            self._write(round(target))
        return self.kbps

    def mbps(self):
        dt = max(1e-6, time.perf_counter() - self.t0)
        return self.bytes * 8 / dt / 1e6
