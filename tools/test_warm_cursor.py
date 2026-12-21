import socket
import threading
import unittest

from warm_cursor import relay


class TestRelay(unittest.TestCase):
    def test_selected_cursor_bytes_and_switch_disconnect(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            chosen = [listener.getsockname()[1]]
            c, s = socket.socketpair()
            worker = threading.Thread(target=relay, args=(s, lambda: chosen[0]))
            worker.start()
            try:
                source, _ = listener.accept()
                with source, c:
                    source.sendall(b'CURS')
                    c.settimeout(2)
                    self.assertEqual(c.recv(4), b'CURS')
                    chosen[0] = None
                    self.assertEqual(c.recv(4), b'')
            finally:
                c.close()
                worker.join(3)
                self.assertFalse(worker.is_alive())


if __name__ == '__main__':
    unittest.main()
