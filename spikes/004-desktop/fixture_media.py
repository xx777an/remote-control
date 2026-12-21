"""Local synthetic viewing fixture, not the live capture/streaming path."""
import socket
from sqlite3 import Error as StorageError
from time import monotonic

from vm_frame import SIZE

_CHECK_SECONDS = 0.1


def receive_fixture_stream(sock, expected_peer, actual_peer, grants, paint, clear):
    """Own the connected socket. Callbacks update only local fixture state."""
    with sock:
        if expected_peer != actual_peer:
            return 0
        lease = grants.open(actual_peer, 'view')
        if lease is None:
            return 0
        deadline = monotonic() + 15
        blank = bytes(SIZE)
        pending = bytearray(SIZE)
        displayed = None
        count = offset = 0
        try:
            while count < 8 and grants.current(lease):
                left = deadline - monotonic()
                if left <= 0:
                    break
                sock.settimeout(min(left, _CHECK_SECONDS))
                try:
                    n = sock.recv_into(memoryview(pending)[offset:])
                except TimeoutError:
                    continue
                if not n:
                    break
                offset += n
                if offset != SIZE:
                    continue
                if monotonic() >= deadline:
                    break
                frame = memoryview(pending).toreadonly()
                grants.run(lease, lambda: paint(frame))
                if displayed is not None:
                    displayed[:] = blank
                displayed, pending = pending, bytearray(SIZE)
                count += 1
                offset = 0
        except (OSError, StorageError):
            pass
        finally:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                clear()
            finally:
                pending[:] = blank
                if displayed is not None:
                    displayed[:] = blank
        return count
