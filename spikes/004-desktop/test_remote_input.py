"""Tests for remote input mapping and dispatch; nothing here touches the real cursor."""
import unittest

import remote_input as ri


class Recorder(ri.RemoteInput):
    def __init__(self, frame=(960, 540), screen=(1920, 1080)):
        super().__init__(frame, screen)
        self.moves, self.buttons, self.wheels, self.keys = [], [], [], []

    def _move(self, x, y):
        self.moves.append((x, y))

    def _button(self, number, down):
        self.buttons.append((number, down))

    def _wheel(self, delta):
        self.wheels.append(delta)

    def _key(self, vk, scan, char, down):
        self.keys.append((vk, scan, char, down))


class MapTest(unittest.TestCase):
    def test_half_scale_is_doubled(self):
        self.assertEqual(ri.map_point((960, 540), (200, 200), (1920, 1080)), (400, 400))

    def test_edge_is_clamped_inside_screen(self):
        self.assertEqual(ri.map_point((960, 540), (959, 539), (1920, 1080)), (1918, 1078))
        self.assertEqual(ri.map_point((960, 540), (-50, 99999), (1920, 1080)), (0, 1078))

    def test_identity_and_upscale(self):
        self.assertEqual(ri.map_point((1920, 1080), (1200, 900), (1920, 1080)), (1200, 900))
        self.assertEqual(ri.map_point((480, 270), (240, 135), (1920, 1080)), (960, 540))

    def test_bad_size(self):
        with self.assertRaises(ValueError):
            ri.map_point((0, 540), (1, 1), (1920, 1080))


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.recorder = Recorder()
        self.recorder.arm()

    def test_move_maps_to_screen(self):
        self.assertEqual(self.recorder.handle({'type': 'mouse_move', 'x': 100, 'y': 50}), 'mouse_move')
        self.assertEqual(self.recorder.moves, [(200, 100)])
        self.assertEqual(self.recorder.last_point, (200, 100))

    def test_button_wheel_key(self):
        self.recorder.handle({'type': 'button', 'button': 1, 'down': 1})
        self.recorder.handle({'type': 'button', 'button': 1, 'down': 0})
        self.recorder.handle({'type': 'wheel', 'delta': -120})
        self.recorder.handle({'type': 'key', 'vk': 65, 'scan': 30, 'char': 0, 'down': 1})
        self.recorder.handle({'type': 'key', 'vk': 0, 'scan': 0, 'char': ord('中'), 'down': 1})
        self.assertEqual(self.recorder.buttons, [(1, 1), (1, 0)])
        self.assertEqual(self.recorder.wheels, [-120])
        self.assertEqual(self.recorder.keys[-1], (0, 0, ord('中'), 1))
        self.assertEqual(''.join(self.recorder.typeahead), '中')
        self.assertEqual(self.recorder.counts, {'mouse_move': 0, 'button': 2, 'wheel': 1, 'key': 2})

    def test_disarmed_session_refuses(self):
        self.recorder.disarm()
        with self.assertRaises(PermissionError):
            self.recorder.handle({'type': 'mouse_move', 'x': 1, 'y': 1})
        self.assertEqual(self.recorder.moves, [])

    def test_ack_is_not_input(self):
        with self.assertRaises(ValueError):
            self.recorder.handle({'type': 'ack', 'sequence': 1})


if __name__ == '__main__':
    unittest.main()
