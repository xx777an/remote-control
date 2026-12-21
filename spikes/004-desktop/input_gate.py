"""In-process gate for a disposable synthetic fixture; no OS or network input."""
from time import monotonic
from uuid import UUID


class FixtureGate:
    """One control grant per fixture instance, on its single event-loop thread.

    Peer identity and desktop state must come from trusted local state, not
    from an input command or an unverified remote claim.
    """
    allowed = frozenset(('fixture:click', 'fixture:key-test'))

    def __init__(self, peer, dispatch, *, clock=monotonic):
        if not isinstance(peer, UUID):
            raise TypeError('fixture peer must be a UUID')
        self._peer, self._dispatch, self._clock = peer, dispatch, clock
        self._deadline = None
        self._armed_once = False
        self._sequence = 1

    def arm(self, peer, desktop):
        if peer != self._peer or desktop != 'default' or self._armed_once:
            return False
        self._armed_once = True
        self._deadline = self._clock() + 15
        return True

    def revoke(self):
        self._deadline = None

    def apply(self, peer, desktop, sequence, action):
        if self._deadline is None:
            return False
        if desktop != 'default' or self._clock() >= self._deadline:
            self.revoke()
            return False
        if (peer != self._peer or type(sequence) is not int or sequence != self._sequence
                or not isinstance(action, str) or action not in self.allowed):
            return False
        self._sequence += 1
        try:
            self._dispatch(action)
        except Exception:
            self.revoke()
            raise
        return True
