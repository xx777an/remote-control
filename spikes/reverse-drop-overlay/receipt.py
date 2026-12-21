"""Isolated one-gesture destination lease; not wired to the viewer.

The fixture calls shown/release as the owned overlay would after painting and
receiving a matching button-up. Coordinates only check the overlay bounds;
they are never used to look up a new directory on release.
"""
from pathlib import Path
from secrets import token_hex

from rtc_drop import pin_directory


class DestinationLease:
    def __init__(self, destination):
        self.destination = destination
        self._pin = pin_directory(destination)
        self._pin.__enter__()
        self.active = True

    def __enter__(self):
        if not self.active:
            raise ValueError('closed destination lease')
        return self

    def close(self):
        if self.active:
            self.active = False
            self._pin.__exit__(None, None, None)

    def __exit__(self, *_):
        self.close()


class DropTarget:
    def __init__(self, ticks):
        self._ticks = ticks
        self._candidate = None

    def close(self):
        if self._candidate is not None:
            self._candidate[-1].close()
            self._candidate = None

    def arm(self, gesture, window, bounds, destination):
        self.close()
        left, top, right, bottom = bounds
        if not gesture or not window or left >= right or top >= bottom:
            raise ValueError('invalid overlay candidate')
        ticket = token_hex(16)
        expiry = self._ticks() + 1000
        self._candidate = [ticket, gesture, window, bounds, expiry, False,
                           DestinationLease(Path(destination))]
        return ticket

    def _get(self, ticket):
        candidate = self._candidate
        if candidate is not None and self._ticks() >= candidate[4]:
            self.close()
            return None
        return candidate if candidate is not None and candidate[0] == ticket else None

    def shown(self, ticket):
        candidate = self._get(ticket)
        if candidate is None:
            return False
        candidate[5] = True
        return True

    def release(self, ticket, gesture, window, x, y):
        candidate = self._get(ticket)
        if candidate is None:
            return None
        _, expected_gesture, expected_window, (l, t, r, b), _, visible, lease = candidate
        self._candidate = None
        if visible and (gesture, window) == (expected_gesture, expected_window) and l <= x < r and t <= y < b:
            return lease
        lease.close()
        return None