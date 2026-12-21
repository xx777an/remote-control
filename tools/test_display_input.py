import unittest

from warm_input import InputRoute, InputOwner


class DisplayInputTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.route = InputRoute(lambda: 0, {0: (0, 0, 100, 100), 3: (-200, 0, 200, 100)}.get,
                                lambda line, s: self.events.append((line, s.get('_rect'))),
                                lambda s: self.events.append(('release buttons', s.get('_rect'))))
        self.owner = InputOwner(self.route, lambda s: self.events.append(('release input', s.get('_rect'))))
        self.a, self.b = {}, {}

    def test_routes_by_connection_and_releases_old_owner_before_new_click(self):
        self.owner('p 5000 5000', self.a)
        self.owner('b 0 d', self.a)
        self.owner('o 3', self.b)
        self.owner('n', self.b)
        self.assertEqual(self.events[-1][0], 'n')
        self.owner('p 5000 5000', self.b)
        self.owner('b 0 d', self.b)
        self.owner('z', self.a)  # late focus-loss from old owner cannot release new keys/buttons
        self.assertEqual(self.events[-3:], [('release input', (0, 0, 100, 100)),
                                            ('p 5000 5000', (-200, 0, 200, 100)),
                                            ('b 0 d', (-200, 0, 200, 100))])
        self.owner.disconnect(self.b)
        self.assertEqual(self.events[-1], ('release input', (-200, 0, 200, 100)))

    def test_invalid_fixed_output_never_falls_back_or_takes_ownership(self):
        self.owner('p 5000 5000', self.a)
        self.owner('o 5', self.b)
        self.owner('p 5000 5000', self.b)
        self.owner('b 0 d', self.b)
        self.owner('w 1', self.a)
        self.assertEqual(self.events, [('p 5000 5000', (0, 0, 100, 100)), ('w 1', (0, 0, 100, 100))])


if __name__ == '__main__':
    unittest.main()
