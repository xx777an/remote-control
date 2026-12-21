"""Windows-user private state; local fixtures only."""
import base64
import concurrent.futures
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from lan_auto_identity import configure, operator, require_private


class NumericStateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='rtc9-state-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(folder.cleanup)
        self.profile = Path(folder.name)
        self.code, self.config = configure(self.profile, '127.0.0.1', numeric=True)

    def test_real_windows_bootstrap_cli_reuses_nine_digit_locator(self):
        script = Path(__file__).with_name('lan_auto_identity.py')
        result = subprocess.run([sys.executable, '-B', str(script), '127.0.0.1', str(self.profile), '--numeric'],
                                capture_output=True, check=True, timeout=12)
        self.assertEqual(result.stdout.decode('utf-8').splitlines(), [self.code, str(self.config)])
        self.assertEqual(result.stderr, b'')

    def test_registration_restores_same_record_and_preserves_on_interrupted_rotation(self):
        from lan_numeric_state import NumericState
        local = 'a' * 64
        store = NumericState(self.config.parent, local)
        registration = base64.b64encode(b'fixture registration').decode('ascii')
        self.assertIsNone(store.registration('012345'))
        store.save_registration('012345', registration)
        require_private(store.root / 'registration.dpapi', operator())
        persisted = (store.root / 'registration.dpapi').read_bytes()
        self.assertNotIn(b'012345', persisted)
        self.assertNotIn(registration.encode('ascii'), persisted)
        self.assertEqual(NumericState(self.config.parent, local).registration('012345'), registration)
        self.assertIsNone(store.registration('123456'))
        self.assertIsNone(NumericState(self.config.parent, 'b' * 64).registration('012345'))
        from unittest.mock import patch
        with patch('lan_numeric_state.win32file.MoveFileEx', side_effect=OSError('fixture interrupted restore')):
            with self.assertRaises(OSError):
                store.save_registration('123456', registration)
        self.assertEqual(store.registration('012345'), registration)
        self.assertEqual(list(store.root.glob('.s91-identity-*')), [])

    def test_remembered_pins_cannot_be_replaced_by_another_key_for_same_locator(self):
        from lan_numeric_state import NumericState
        store = NumericState(self.config.parent, 'a' * 64)
        code, one, two = '012345678', '1' * 64, '2' * 64
        self.assertIsNone(store.expected(code))
        with concurrent.futures.ThreadPoolExecutor(2) as executor:
            call = executor.map(lambda pin: store.bind_success(code, pin), (one, two))
            self.assertEqual(sorted(call), [False, True])
        actual = NumericState(self.config.parent, 'a' * 64).expected(code)
        self.assertIn(actual, (one, two))
        self.assertFalse(store.bind_success(code, next(pin for pin in (one, two) if pin != actual)))
        self.assertEqual(store.expected(code), actual)
        self.assertTrue(store.bind_success('987654321', actual))
        self.assertEqual(store.expected('987654321'), actual)
        for invalid in ('../test.x', '１２３４５６７８９', '12345678'):
            with self.assertRaises(ValueError):
                store.expected(invalid)
