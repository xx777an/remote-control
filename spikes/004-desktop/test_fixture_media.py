import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

from device_grants import DeviceGrants
from fixture_media import receive_fixture_stream
from vm_frame import SIZE


class ObservedReceiver:
    def __init__(self, sock):
        self.sock = sock
        self.total = 0
        self.partial_received = Event()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.sock.close()

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def recv_into(self, view):
        n = self.sock.recv_into(view)
        self.total += n
        if self.total >= SIZE + 4096:
            self.partial_received.set()
        return n


class MediaTests(unittest.TestCase):
    def test_revocation_clears_display_and_drops_any_partial_frame(self):
        for partial in (b'', b'\x99' * 4096):
            with self.subTest(partial=bool(partial)), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'grants.sqlite'
                peer = uuid4()
                grants = DeviceGrants(path)
                grants.grant(peer, control=False)
                history, visible, buffers = [], [], []
                drawn = Event()

                def paint(frame):
                    history.append(bytes(frame))
                    buffers.append(frame)
                    visible[:] = [frame]
                    drawn.set()

                client, receiver = socket.socketpair()
                observed = ObservedReceiver(receiver)
                with client, receiver, ThreadPoolExecutor(1) as pool:
                    client.settimeout(1.5)
                    worker = pool.submit(receive_fixture_stream, observed, peer, peer,
                                         DeviceGrants(path), paint, visible.clear)
                    try:
                        frame = b'\x33' * SIZE
                        client.sendall(frame)
                        self.assertTrue(drawn.wait(1.5))
                        if partial:
                            client.sendall(partial)
                            self.assertTrue(observed.partial_received.wait(1.5))
                        self.assertEqual(bytes(visible[0]), frame)
                        grants.revoke(peer)
                        grants.grant(peer, control=False)
                        self.assertEqual(worker.result(timeout=1.5), 1)
                        try:
                            self.assertEqual(client.recv(1), b'')
                        except ConnectionResetError:
                            pass
                    finally:
                        client.close()
                self.assertEqual(history, [frame])
                self.assertEqual(visible, [])
                self.assertEqual(bytes(buffers[0]), bytes(SIZE))

    def test_unpaired_peer_never_paints(self):
        with tempfile.TemporaryDirectory() as tmp:
            grants = DeviceGrants(Path(tmp) / 'grants.sqlite')
            peer = uuid4()
            client, receiver = socket.socketpair()
            with client, receiver:
                self.assertEqual(receive_fixture_stream(receiver, peer, peer, grants,
                    lambda _: self.fail('unpaired device painted'), lambda: None), 0)
