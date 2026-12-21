import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from device_grants import DeviceGrants, Lease
from fixture_channel import FixtureState, exchange, send_action


class GrantTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'grants.sqlite'
        self.db = DeviceGrants(self.path)
        self.peer = uuid4()

    def test_reload_scope_and_regrant_do_not_resurrect_old_grant(self):
        self.assertIsNone(self.db.open(self.peer, 'view'))
        with self.assertRaises(PermissionError):
            self.db.run(Lease(self.peer, 'control', None), lambda: self.fail('missing grant ran'))
        self.db.grant(self.peer, control=False)
        reopened = DeviceGrants(self.path)
        self.assertIsNone(reopened.open(self.peer, 'control'))
        self.assertIsNotNone(reopened.open(self.peer, 'view'))
        self.db.grant(self.peer, control=True)
        lease = reopened.open(self.peer, 'control')
        self.assertIsNotNone(lease)
        self.db.revoke(self.peer)
        self.assertIsNone(DeviceGrants(self.path).open(self.peer, 'view'))
        self.db.grant(self.peer, control=True)
        with self.assertRaises(PermissionError):
            reopened.run(lease, lambda: self.fail('stale grant ran'))
        self.assertEqual(reopened.run(reopened.open(self.peer, 'control'), lambda: 5), 5)

    def test_revoke_stops_existing_fixture_connection(self):
        self.db.grant(self.peer, control=True)
        state = FixtureState()
        client, server = socket.socketpair()
        def serve():
            with server:
                return exchange(server, self.peer, self.peer, lambda: 'default', state, grants=DeviceGrants(self.path))
        with client, ThreadPoolExecutor(1) as pool:
            client.settimeout(2)
            future = pool.submit(serve)
            self.assertEqual(send_action(client, 1, 'fixture:click'), (True, True, ''))
            self.db.revoke(self.peer)
            with self.assertRaises((EOFError, ConnectionResetError)):
                send_action(client, 2, 'fixture:key-test')
            self.assertEqual(future.result(timeout=3), 1)
        self.assertEqual(state.text, '')

    def test_idle_and_partial_connections_close_without_another_command(self):
        for partial in (b'', b'\x00\x00'):
            with self.subTest(partial=bool(partial)):
                self.db.grant(self.peer, control=True)
                state = FixtureState()
                client, server = socket.socketpair()

                def serve():
                    with server:
                        return exchange(server, self.peer, self.peer, lambda: 'default', state,
                                        grants=DeviceGrants(self.path))

                with client, ThreadPoolExecutor(1) as pool:
                    client.settimeout(1.5)
                    future = pool.submit(serve)
                    try:
                        self.assertEqual(send_action(client, 1, 'fixture:click'), (True, True, ''))
                        if partial:
                            client.sendall(partial)
                        self.db.revoke(self.peer)
                        self.db.grant(self.peer, control=True)
                        try:
                            self.assertEqual(client.recv(1), b'')
                        except ConnectionResetError:
                            pass
                        self.assertEqual(future.result(timeout=1.5), 1)
                    finally:
                        client.close()
                self.assertEqual(state.text, '')
