"""One-frame receiver for the isolated Hyper-V lab."""
from time import monotonic

SIZE = 640 * 360 * 4


def receive(peer, timeout=6):
    deadline = monotonic() + timeout
    frame = bytearray(SIZE)
    view = memoryview(frame)
    pos = 0
    try:
        while pos < SIZE:
            left = deadline - monotonic()
            if left <= 0:
                raise TimeoutError('frame deadline')
            peer.settimeout(left)
            n = peer.recv_into(view[pos:])
            if not n:
                raise ValueError('truncated frame')
            pos += n
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError('frame deadline')
        peer.settimeout(left)
        if peer.recv(1):
            raise ValueError('extra frame data')
        return frame
    except BaseException:
        frame[:] = bytes(SIZE)
        raise
