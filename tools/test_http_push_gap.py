"""Exercise the feed-arrival gap probe without importing the CLI server."""
import ast
import unittest
from pathlib import Path


class TestPushGap(unittest.TestCase):
    def test_reports_only_long_gaps(self):
        tree = ast.parse(Path(__file__).with_name('native_stream.py').read_text('utf8'))
        cls = next(x for x in tree.body if getattr(x, 'name', '') == 'PushGap')
        scope = {}
        exec(compile(ast.Module([cls], []), '<probe>', 'exec'), scope)
        g = scope['PushGap']()
        self.assertIsNone(g.record(10.0, 900, 1))
        self.assertIsNone(g.record(10.050, 900 + 450, 7))
        a = g.record(10.400, 900 + 3150, 40)
        self.assertAlmostEqual(a['gap_ms'], 350)
        self.assertEqual(a['feed'], 40)


if __name__ == '__main__':
    unittest.main()
