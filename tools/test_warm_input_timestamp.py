"""A move the client stamps with its send time must still route like a plain move.

The viewer appends a millisecond timestamp to every move so the sink can report
one-way latency.  Routing used to accept exactly three fields, so a stamped move
was dropped: the pointer never got positioned and every later click was discarded
by the "not positioned" guard.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import warm_input  # noqa: E402


class StampedMoveRoute(unittest.TestCase):
    def setUp(self):
        self.seen = []
        self.route = warm_input.InputRoute(
            lambda: 0,
            lambda index: (0, 0, 1920, 1080),
            lambda line, state: self.seen.append(line),
            lambda state: None,
        )
        self.state = {}

    def test_stamped_move_positions_and_lets_clicks_through(self):
        self.route('p 5000 5000 1734567890123', self.state)
        self.assertTrue(self.state.get('_positioned'))
        self.route('b 0 d', self.state)
        self.route('b 0 u', self.state)
        self.assertEqual(self.seen, ['p 5000 5000 1734567890123', 'b 0 d', 'b 0 u'])

    def test_unstamped_move_still_works(self):
        self.route('p 4000 4000', self.state)
        self.route('b 0 d', self.state)
        self.assertEqual(self.seen, ['p 4000 4000', 'b 0 d'])

    def test_click_without_any_move_stays_blocked(self):
        self.route('b 0 d', self.state)
        self.assertEqual(self.seen, [])

    def test_out_of_range_coordinate_is_rejected(self):
        self.route('p 20000 5000 7', self.state)
        self.assertFalse(self.state.get('_positioned'))
        self.assertEqual(self.seen, [])


if __name__ == '__main__':
    unittest.main()
