"""Fixed synthetic commands over an already connected local lab socket.

No listener, OS input, or credential handling. The caller pins the peer and
supplies the desktop classification independently of the command stream.
"""
import struct
from sqlite3 import Error as StorageError
from time import monotonic

from input_gate import FixtureGate

_REQUEST = struct.Struct('!IB')
_REPLY = struct.Struct('!BBI')
_ACTIONS = {1: 'fixture:click', 2: 'fixture:key-test'}
_CODES = {action: code for code, action in _ACTIONS.items()}
_LEASE_CHECK_SECONDS = 0.1


class FixtureState:
    def __init__(self):
        self.green = False
        self.text = ''

    def apply(self, action):
        if action == _ACTIONS[1]:
            self.green = not self.green
        elif action == _ACTIONS[2]:
            self.text = '中'
        else:
            raise ValueError('unknown fixture action')


def _read(sock, size, deadline=None, watch=None):
    data = bytearray()
    while len(data) < size:
        if watch is not None and not watch():
            raise PermissionError('fixture session revoked')
        if deadline is not None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError('fixture deadline')
            sock.settimeout(min(remaining, _LEASE_CHECK_SECONDS) if watch is not None else remaining)
        try:
            chunk = sock.recv(size - len(data))
        except TimeoutError:
            if watch is None:
                raise
            continue
        if not chunk:
            if data:
                raise EOFError('partial fixture packet')
            return None
        data += chunk
    return data


def exchange(sock, expected_peer, actual_peer, desktop, fixture, *, grants=None):
    if actual_peer != expected_peer:
        return 0
    dispatch = fixture.apply
    watch = None
    if grants is not None:
        lease = grants.open(actual_peer, 'control')
        if lease is None:
            return 0

        def watch():
            return grants.current(lease)

        def dispatch(action):
            grants.run(lease, lambda: fixture.apply(action))

    gate = FixtureGate(expected_peer, dispatch)
    if not gate.arm(actual_peer, desktop()):
        return 0
    deadline = monotonic() + 15
    accepted = 0
    try:
        while (packet := _read(sock, _REQUEST.size, deadline, watch)) is not None:
            seq, opcode = _REQUEST.unpack(packet)
            ok = gate.apply(actual_peer, desktop(), seq, _ACTIONS.get(opcode))
            accepted += ok
            if watch is not None and not watch():
                break
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            sock.settimeout(min(remaining, _LEASE_CHECK_SECONDS) if watch is not None else remaining)
            sock.sendall(_REPLY.pack(ok, fixture.green, ord(fixture.text) if fixture.text else 0))
    except (EOFError, OSError, StorageError):
        pass
    finally:
        gate.revoke()
    return accepted


def send_action(sock, sequence, action):
    sock.sendall(_REQUEST.pack(sequence, _CODES[action]))
    packet = _read(sock, _REPLY.size)
    if packet is None:
        raise EOFError('missing fixture reply')
    ok, green, char = _REPLY.unpack(packet)
    if ok not in (0, 1) or green not in (0, 1) or char not in (0, ord('中')):
        raise ValueError('invalid fixture reply')
    return bool(ok), bool(green), chr(char) if char else ''
