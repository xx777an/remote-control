import unittest
from windows_clipboard_fixture import SAMPLE, run_once


class NativeClipboardFixtureTests(unittest.TestCase):
    def test_writes_before_reading_and_checks_exact_multiline(self):
        calls = []
        def put(text):
            calls.append(('write', text))
        def get():
            calls.append(('read', None))
            return SAMPLE.replace('\n', '\r\n')
        self.assertTrue(run_once(put, get))
        self.assertEqual(calls, [('write', SAMPLE), ('read', None)])

    def test_write_failure_never_reads_existing_clipboard(self):
        def put(_):
            raise OSError('fixture copy failed')
        with self.assertRaises(OSError):
            run_once(put, lambda: self.fail('read happened before successful write'))

    def test_intervening_copy_is_not_accepted(self):
        self.assertFalse(run_once(lambda _: None, lambda: 'other private clipboard content'))
