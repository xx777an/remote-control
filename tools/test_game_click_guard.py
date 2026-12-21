import unittest
from unittest.mock import patch
import input_server as s


class Guard(unittest.TestCase):
    def setUp(self):
        self.stats = dict(game=0, btn=0, wheel=0, bad=0)
        self.sent = []
        self.target = 101
        self.allowed = True
        for name, fn in dict(game_on=lambda: True, game_off=lambda *_: True,
                             pick_game_window=lambda: self.target,
                             game_point_allowed=lambda hwnd: self.allowed and hwnd == 101,
                             mouse=lambda *args: self.sent.append(args) or 1).items():
            p = patch.object(s, name, fn, create=True)
            p.start()
            self.addCleanup(p.stop)

    def feed(self, *lines):
        for line in lines:
            s.handle(line, self.stats)

    def test_outside_press_release_and_wheel_are_blocked(self):
        self.feed('g 1')
        self.allowed = False
        self.feed('b 0 d', 'b 0 u', 'w 1')
        self.assertEqual(self.sent, [])

    def test_inside_click_and_release_after_leaving(self):
        self.feed('g 1', 'b 0 d')
        self.allowed = False
        self.feed('b 0 u', 'b 0 d', 'b 0 u')
        self.assertEqual(self.sent, [(s.MOUSEEVENTF_LEFTDOWN,), (s.MOUSEEVENTF_LEFTUP,)])

    def test_no_target_never_binds_next_window(self):
        self.target = None
        self.feed('g 1')
        self.target = 101
        self.feed('g 1', 'b 0 d', 'b 0 u')
        self.assertEqual(self.sent, [])
        self.feed('g 0', 'g 1', 'b 0 d', 'b 0 u')
        self.assertEqual(self.sent, [(s.MOUSEEVENTF_LEFTDOWN,), (s.MOUSEEVENTF_LEFTUP,)])

    def test_acceleration_failure_does_not_disable_guard(self):
        self.allowed = False
        with patch.object(s, 'game_on', return_value=False):
            self.feed('g 1', 'b 0 d', 'b 0 u', 'w 1')
        self.assertEqual(self.sent, [])
        self.assertEqual(self.stats['blocked_pointer'], 2)

    def test_disconnect_releases_accepted_press(self):
        import socket
        client, server = socket.socketpair()
        with client, server:
            client.sendall(b'g 1\nb 0 d\n')
            client.shutdown(socket.SHUT_WR)
            class Loopback:
                def setsockopt(self, *_): pass
                def settimeout(self, *_): pass
                recv = server.recv
                close = server.close
            s.serve(Loopback(), ('test', 0), self.stats)
        self.assertEqual(self.sent, [(s.MOUSEEVENTF_LEFTDOWN,), (s.MOUSEEVENTF_LEFTUP,)])

    def test_exit_releases_and_does_not_forward_extra_up(self):
        self.feed('g 1', 'b 0 d', 'g 0', 'b 0 u', 'b 0 d', 'b 0 u')
        self.assertEqual(self.sent, [(s.MOUSEEVENTF_LEFTDOWN,), (s.MOUSEEVENTF_LEFTUP,)] * 2)


if __name__ == '__main__':
    unittest.main()
