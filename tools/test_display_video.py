from types import SimpleNamespace
import unittest

from warm_route import DisplaySubscribers


class DisplayVideoTest(unittest.TestCase):
    def test_one_display_does_not_send_to_another_or_duplicate_dock(self):
        legacy, left, right = ('127.0.0.1', 1), ('127.0.0.1', 2), ('127.0.0.1', 3)
        now = [0]
        routes = DisplaySubscribers(clock=lambda: now[0], lease=6)
        a, b = SimpleNamespace(), SimpleNamespace()
        self.assertTrue(routes.renew(left, a))
        self.assertTrue(routes.renew(right, b))
        self.assertFalse(routes.renew(left, a))
        self.assertEqual(routes.targets(a), [left])
        self.assertEqual(routes.targets(b), [right])
        routes.disconnect(right)
        self.assertEqual(routes.targets(b), [])
        now[0] = 6
        self.assertEqual(routes.targets(a), [])
        self.assertNotIn(legacy, routes.targets(a))


if __name__ == '__main__':
    unittest.main()
