import unittest
from warm_input import InputRoute


class TestRoute(unittest.TestCase):
    def test_click_requires_position_on_current_screen_and_releases_old(self):
        selected = [0]
        result = []
        route = InputRoute(lambda: selected[0], lambda i: (i * -1920, 0, 1920, 1080),
                           lambda text, st: result.append((text, st.get('_rect'))),
                           lambda st: result.append(('release', None)))
        st = {}
        route('b 0 d', st)
        route('p 5000 5000', st)
        route('b 0 d', st)
        selected[0] = 1
        route('b 0 d', st)
        route('b 0 u', st)
        route('p 5000 5000', st)
        route('b 0 d', st)
        left = (-1920, 0, 1920, 1080)
        main = (0, 0, 1920, 1080)
        self.assertEqual(result, [('p 5000 5000', main), ('b 0 d', main), ('release', None),
                                  ('p 5000 5000', left), ('b 0 d', left)])

    def test_missing_rectangle_never_uses_virtual_desktop(self):
        sent = []
        route = InputRoute(lambda: 1, lambda _: None, lambda *a: sent.append(a), lambda _: None)
        route('p 5000 5000', {})
        self.assertFalse(sent)


if __name__ == '__main__':
    unittest.main()
