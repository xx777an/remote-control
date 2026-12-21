import socket
import unittest
from vm_frame import receive, SIZE

class FrameTests(unittest.TestCase):
    def test_exact_frame(self):
        a, b = socket.socketpair()
        with a, b:
            from threading import Thread
            t = Thread(target=lambda: (a.sendall(bytes([127])*SIZE), a.shutdown(socket.SHUT_WR)))
            t.start()
            self.assertEqual(receive(b), bytes([127])*SIZE)
            t.join()

    def test_preview_color_order(self):
        from vm_preview import rgb_pixels
        self.assertEqual(rgb_pixels(bytes([66, 33, 22, 255])*(SIZE//4)), bytes([22, 33, 66])*(SIZE//4))
        with self.assertRaises(ValueError):
            rgb_pixels(b'broken')

    def test_truncated_frame(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(b'short')
            a.shutdown(socket.SHUT_WR)
            with self.assertRaises(ValueError):
                receive(b)

    def test_extra_data(self):
        a, b = socket.socketpair()
        with a, b:
            from threading import Thread
            t = Thread(target=lambda: (a.sendall(bytes(SIZE+1)), a.shutdown(socket.SHUT_WR)))
            t.start()
            with self.assertRaises(ValueError):
                receive(b)
            t.join()
