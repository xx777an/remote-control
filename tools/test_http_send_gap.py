"""Exercise the send-gap probe without importing the CLI stream server."""
import ast
import unittest
from pathlib import Path


class TestSendGap(unittest.TestCase):
    def test_wait_vs_blocked_write(self):
        tree = ast.parse(Path(__file__).with_name('native_stream.py').read_text('utf8'))
        cls = next(x for x in tree.body if getattr(x, 'name', '') == 'HttpSendGap')
        scope = {}
        exec(compile(ast.Module([cls], []), '<probe>', 'exec'), scope)
        g = scope['HttpSendGap']()
        self.assertIsNone(g.record(1., 1.001, 1.002, 4, 300, 1, 1))
        a = g.record(1.270, 1.271, 1.272, 5, 1000, 1, 1)
        self.assertAlmostEqual(a['before_write_ms'], 269)
        self.assertAlmostEqual(a['fetch_ms'], 270-2)
        self.assertAlmostEqual(a['write_ms'], 1)
        self.assertEqual(a['pts_delta'], 700)
        self.assertIsNone(g.record(1.280, 1.281, 1.490, 6, 1700, 1, 1))
        b = g.record(4., 4.001, 4.270, 7, 2400, 9, 8)
        self.assertAlmostEqual(b['write_ms'], 269)
        self.assertEqual(b['batch'], 9)
        self.assertEqual(b['queued_after'], 8)


if __name__ == '__main__':
    unittest.main()
