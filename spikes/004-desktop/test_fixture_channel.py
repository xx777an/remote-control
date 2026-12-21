import socket
import struct
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

from fixture_channel import FixtureState, exchange, send_action


class ChannelTests(unittest.TestCase):
    def check_channel(self, client, server, peer):
        state = FixtureState()
        desktop = ['default']
        with client, server, ThreadPoolExecutor(1) as pool:
            client.settimeout(3)
            job = pool.submit(exchange, server, peer, peer, lambda: desktop[0], state)
            self.assertEqual(send_action(client, 1, 'fixture:click'), (True, True, ''))
            self.assertEqual(send_action(client, 1, 'fixture:click'), (False, True, ''))
            self.assertEqual(send_action(client, 2, 'fixture:key-test'), (True, True, '中'))
            desktop[0] = 'locked'
            self.assertEqual(send_action(client, 3, 'fixture:click'), (False, True, '中'))
            desktop[0] = 'default'
            self.assertEqual(send_action(client, 3, 'fixture:click'), (False, True, '中'))
            client.shutdown(socket.SHUT_WR)
            self.assertEqual(job.result(timeout=3), 2)
        self.assertTrue(state.green)
        self.assertEqual(state.text, '中')

    def test_local_socket(self):
        self.check_channel(*socket.socketpair(), uuid4())

    @unittest.skipUnless(hasattr(socket, 'AF_HYPERV'), 'Hyper-V sockets unavailable')
    def test_hyperv_loopback(self):
        family = (socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW)
        with socket.socket(*family) as listener:
            listener.settimeout(3)
            listener.bind((socket.HV_GUID_LOOPBACK, str(uuid4())))
            listener.listen(1)
            with socket.socket(*family) as client:
                client.settimeout(3)
                client.connect(listener.getsockname())
                server, remote = listener.accept()
                self.check_channel(client, server, UUID(remote[0]))

    def test_wrong_peer_and_truncated_request(self):
        expected = uuid4()
        for actual, packet in ((uuid4(), struct.pack('!IB', 1, 1)), (expected, b'\x00\x00')):
            with self.subTest(actual=actual):
                state = FixtureState()
                client, server = socket.socketpair()
                with client, server:
                    client.sendall(packet)
                    client.shutdown(socket.SHUT_WR)
                    self.assertEqual(exchange(server, expected, actual, lambda: 'default', state), 0)
                self.assertFalse(state.green)
                self.assertEqual(state.text, '')
