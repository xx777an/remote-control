import unittest

from capture_pool import CapturePool


class Worker:
    def __init__(self, output):
        self.output = output
        self.closed = False

    def close(self):
        self.closed = True


class CapturePoolTests(unittest.TestCase):
    def setUp(self):
        self.started = []
        self.outputs = [0, 1, 2]
        self.now = 0

        def start(i):
            w = Worker(i)
            self.started.append(w)
            return w

        self.pool = CapturePool(lambda: self.outputs, start, clock=lambda: self.now, lease=5)

    def test_all_outputs_start_once_and_selection_reuses_worker(self):
        self.pool.renew('viewer')
        original = list(self.started)
        self.assertEqual([w.output for w in original], [0, 1, 2])
        for i in (2, 1, 0, 2):
            self.assertIs(self.pool.select(i), original[i])
        self.pool.renew('viewer')
        self.assertEqual(self.started, original)

    def test_single_output_and_explicit_disconnect(self):
        self.outputs = [0]
        self.pool.renew('viewer')
        self.assertEqual(len(self.started), 1)
        self.pool.disconnect('viewer')
        self.assertTrue(self.started[0].closed)
        self.assertEqual(self.pool.outputs, ())
        with self.assertRaises(KeyError):
            self.pool.select(0)

    def test_last_viewer_and_abrupt_expiry(self):
        self.pool.renew('one')
        self.now = 2
        self.pool.renew('two')
        self.pool.disconnect('one')
        self.assertFalse(any(w.closed for w in self.started))
        self.now = 7
        self.pool.expire()
        self.assertTrue(all(w.closed for w in self.started))

    def test_start_failure_unwinds_existing_workers(self):
        start = self.pool.start_worker
        def fail(i):
            if i == 1:
                raise OSError('cannot start')
            return start(i)
        self.pool.start_worker = fail
        with self.assertRaises(OSError):
            self.pool.renew('viewer')
        self.assertEqual(self.pool.outputs, ())
        self.assertTrue(self.started[0].closed)


if __name__ == '__main__':
    unittest.main()
