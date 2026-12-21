"""Tests for the desktop-session wire format; no screen capture, no network."""
import os
import socket
import threading
import unittest

import session_channel as sc


def message(payload, frame_id=1, chunk_size=sc.MAX_CHUNK):
    return list(sc.chunks(payload, frame_id, chunk_size))


class ChunkTest(unittest.TestCase):
    def test_single_chunk_round_trip(self):
        payload = b'\xff\xd8small\xff\xd9'
        parts = message(payload)
        self.assertEqual(len(parts), 1)
        magic, frame_id, index, count, length = sc.HEADER.unpack(parts[0][:sc.HEADER.size])
        self.assertEqual((magic, frame_id, index, count, length), (sc.MAGIC, 1, 0, 1, len(payload)))
        self.assertEqual(sc.Reassembler().feed(parts[0]), payload)

    def test_multi_chunk_round_trip(self):
        payload = os.urandom(sc.MAX_CHUNK * 2 + 100)
        parts = message(payload, frame_id=7)
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(len(p) - sc.HEADER.size <= sc.MAX_CHUNK for p in parts))
        sink = sc.Reassembler()
        results = [sink.feed(p) for p in parts]
        self.assertEqual(results[:2], [None, None])
        self.assertEqual(results[2], payload)

    def test_empty_payload_rejected(self):
        with self.assertRaises(ValueError):
            list(sc.chunks(b'', 1))

    def test_consecutive_frames(self):
        sink = sc.Reassembler()
        first, second = b'one', b'two'
        for part in message(first, 1) + message(second, 2):
            done = sink.feed(part)
        self.assertEqual(done, second)
        self.assertIsNone(sink.frame_id)


class RejectTest(unittest.TestCase):
    def test_short_message(self):
        with self.assertRaises(ValueError):
            sc.Reassembler().feed(b'SCR2')

    def test_bad_magic(self):
        part = bytearray(message(b'abc')[0])
        part[0:4] = b'SCR1'
        with self.assertRaises(ValueError):
            sc.Reassembler().feed(bytes(part))

    def test_frame_must_start_at_zero(self):
        parts = message(os.urandom(sc.MAX_CHUNK + 10))
        with self.assertRaises(ValueError):
            sc.Reassembler().feed(parts[1])

    def test_chunk_out_of_order(self):
        parts = message(os.urandom(sc.MAX_CHUNK * 2 + 5))
        sink = sc.Reassembler()
        sink.feed(parts[0])
        with self.assertRaises(ValueError):
            sink.feed(parts[2])

    def test_chunk_length_mismatch(self):
        part = bytearray(message(b'abcdef')[0])
        sc.HEADER.pack_into(part, 0, sc.MAGIC, 1, 0, 1, 5)
        with self.assertRaises(ValueError):
            sc.Reassembler().feed(bytes(part))

    def test_payload_cap(self):
        sink = sc.Reassembler(max_payload=4)
        parts = message(b'abcdefgh', chunk_size=4)
        sink.feed(parts[0])
        with self.assertRaises(ValueError):
            sink.feed(parts[1])


class SocketTest(unittest.TestCase):
    def setUp(self):
        self.left, self.right = socket.socketpair()
        self.right.settimeout(10)

    def tearDown(self):
        self.left.close()
        self.right.close()

    def viewer(self, token, received, acks=True, expected=None):
        def loop():
            try:
                sc.receiver_handshake(self.right, token)
                sink = sc.Reassembler()
                while True:
                    first = self.right.recv(1)
                    if not first:
                        break
                    if first == sc.END:
                        break
                    header = first + sc.read_exact(self.right, sc.HEADER.size - 1)
                    magic, frame_id, index, count, length = sc.HEADER.unpack(header)
                    body = sc.read_exact(self.right, length)
                    payload = sink.feed(header + body)
                    if payload is not None:
                        received.append((frame_id, payload))
                        self.right.sendall(sc.ack(frame_id) if acks else sc.ack(0))
                        if expected is not None and len(received) >= expected:
                            break
            except Exception as error:  # noqa: BLE001 - surfaced through the list
                received.append(('error', error))
        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        return thread

    def test_stream_three_frames(self):
        token = os.urandom(32)
        seen = []
        thread = self.viewer(token, seen, expected=3)
        payloads = iter([b'frame-one', b'frame-two', b'frame-three'])
        sizes = []

        def fake_capture(quality, scale):
            payload = next(payloads)
            sizes.append((quality, scale))
            return payload, (960, 540)

        count = sc.stream_desktop(self.left, token, deadline_seconds=30, fps=200,
                                  capture_fn=fake_capture, max_frames=3,
                                  on_frame=lambda n, size, payload, fid: None)
        thread.join(5)
        self.assertEqual(count, 3)
        self.assertEqual([p for _, p in seen], [b'frame-one', b'frame-two', b'frame-three'])
        self.assertEqual([f for f, _ in seen], [1, 2, 3])
        self.assertEqual(len(sizes), 3)

    def test_bad_viewer_token(self):
        token = os.urandom(32)
        def wrong():
            self.right.sendall(os.urandom(32))
        threading.Thread(target=wrong, daemon=True).start()
        with self.assertRaises(PermissionError):
            sc.stream_desktop(self.left, token, capture_fn=lambda **_: (b'x', (1, 1)))

    def test_viewer_rejects_sender(self):
        token = os.urandom(32)
        def reject():
            self.right.sendall(sc.token_digest(token))
            self.right.recv(32)
            self.right.sendall(sc.REJECT)
        threading.Thread(target=reject, daemon=True).start()
        with self.assertRaises(PermissionError):
            sc.stream_desktop(self.left, token, capture_fn=lambda **_: (b'x', (1, 1)))

    def test_ack_mismatch_stops(self):
        token = os.urandom(32)
        self.viewer(token, [], acks=False)
        with self.assertRaises(RuntimeError):
            sc.stream_desktop(self.left, token, deadline_seconds=10, capture_fn=lambda **_: (b'x', (1, 1)))

    def test_deadline_stops_without_frames(self):
        token = os.urandom(32)
        thread = self.viewer(token, [])
        count = sc.stream_desktop(self.left, token, deadline_seconds=-1, capture_fn=lambda **_: (b'x', (1, 1)))
        self.assertEqual(count, 0)
        thread.join(5)

    def test_receiver_rejects_wrong_token(self):
        token = os.urandom(32)
        left, right = socket.socketpair()
        try:
            def sender():
                right.sendall(sc.token_digest(os.urandom(32)))
            threading.Thread(target=sender, daemon=True).start()
            with self.assertRaises(PermissionError):
                sc.receiver_handshake(left, token, timeout=2)
        finally:
            left.close()
            right.close()


class InputTest(unittest.TestCase):
    def setUp(self):
        self.left, self.right = socket.socketpair()
        self.right.settimeout(10)

    def tearDown(self):
        self.left.close()
        self.right.close()

    def test_message_round_trip(self):
        sent = [sc.mouse_move(10, 20), sc.button(1, 1), sc.wheel(-120), sc.key(65, 30, 0, 1)]
        payload = b''.join(sent)
        self.right.sendall(payload)
        messages = [sc.read_message(self.left) for _ in sent]
        self.assertEqual(messages[0], {'type': 'mouse_move', 'x': 10, 'y': 20})
        self.assertEqual(messages[1], {'type': 'button', 'button': 1, 'down': 1})
        self.assertEqual(messages[2], {'type': 'wheel', 'delta': -120})
        self.assertEqual(messages[3], {'type': 'key', 'vk': 65, 'scan': 30, 'char': 0, 'down': 1})

    def test_unknown_message_rejected(self):
        self.right.sendall(b'')
        with self.assertRaises(ValueError):
            sc.read_message(self.left)

    def test_bad_button_rejected(self):
        self.right.sendall(sc.BUTTON_MSG.pack(sc.BUTTON, 4, 1))
        with self.assertRaises(ValueError):
            sc.read_message(self.left)

    def test_out_of_range_coordinate_rejected(self):
        self.right.sendall(sc.MOVE_MSG.pack(sc.MOUSE_MOVE, sc.MAX_COORD, 0))
        with self.assertRaises(ValueError):
            sc.read_message(self.left)

    def test_encoder_limits(self):
        for arguments in ((sc.MAX_COORD, 0), (0, -1)):
            with self.assertRaises(ValueError):
                sc.mouse_move(*arguments)
        with self.assertRaises(ValueError):
            sc.button(0, 1)
        with self.assertRaises(ValueError):
            sc.key(300, 0, 0, 1)
        with self.assertRaises(ValueError):
            sc.wheel(40000)

    def test_input_reaches_callback_before_ack(self):
        token = os.urandom(32)

        def viewer():
            sc.receiver_handshake(self.right, token)
            sc.Reassembler()
            while True:
                first = self.right.recv(1)
                if not first or first == sc.END:
                    return
                header = first + sc.read_exact(self.right, sc.HEADER.size - 1)
                _, frame_id, index, count, length = sc.HEADER.unpack(header)
                body = sc.read_exact(self.right, length)
                if index == count - 1:
                    self.right.sendall(sc.mouse_move(120, 80) + sc.key(65, 30, 0, 1) + sc.ack(frame_id))

        thread = threading.Thread(target=viewer, daemon=True)
        thread.start()
        seen = []
        count = sc.stream_desktop(self.left, token, deadline_seconds=30, fps=200, capture_fn=lambda **_: (b'x', (960, 540)),
                                  max_frames=2, on_input=seen.append)
        thread.join(5)
        self.assertEqual(count, 2)
        self.assertEqual([m['type'] for m in seen], ['mouse_move', 'key', 'mouse_move', 'key'])
        self.assertEqual(seen[0]['x'], 120)

    def test_input_without_handler_rejected(self):
        token = os.urandom(32)

        def viewer():
            try:
                sc.receiver_handshake(self.right, token)
                while True:
                    first = self.right.recv(1)
                    if not first or first == sc.END:
                        return
                    header = first + sc.read_exact(self.right, sc.HEADER.size - 1)
                    _, frame_id, index, count, length = sc.HEADER.unpack(header)
                    sc.read_exact(self.right, length)
                    if index == count - 1:
                        self.right.sendall(sc.button(1, 1) + sc.ack(frame_id))
            except OSError:
                return

        threading.Thread(target=viewer, daemon=True).start()
        with self.assertRaises(PermissionError):
            sc.stream_desktop(self.left, token, deadline_seconds=30, fps=200, capture_fn=lambda **_: (b'x', (960, 540)),
                              max_frames=1)


if __name__ == '__main__':
    unittest.main()
