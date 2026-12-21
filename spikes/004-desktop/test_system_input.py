"""Exercise only the disposable, foreground-owned Windows fixture."""
import os
import subprocess
import unittest
from pathlib import Path

WORKER = Path(__file__).with_name('ComposedWorker.ps1')


class SystemInputTest(unittest.TestCase):
    def test_invalid_target_rejected_without_injecting_input(self):
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-STA', '-File',
             str(WORKER), '-SystemInput'],
            input='fixture:wrong-target\nfixture:unknown\n',
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.splitlines(), ['wrong-target-refused', 'rejected'])

    @unittest.skipUnless(os.environ.get('RUN_FOREGROUND_INPUT_TEST') == '1',
                         'foreground desktop input is opt-in')
    def test_guarded_mouse_and_keyboard_reach_the_fixture(self):
        completed = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-STA', '-File',
             str(WORKER), '-SystemInput'],
            input='fixture:wrong-target\nfixture:click\nfixture:text\nfixture:unknown\n',
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.splitlines(),
                         ['wrong-target-refused', 'clicked', 'typed', 'rejected'])


if __name__ == '__main__':
    unittest.main()
