"""Read-only checks for the foreground gate. Never injects anything."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent


class ForegroundPreflight(unittest.TestCase):
    def test_pinned_vm_is_never_green_without_guest_validation(self):
        script = HERE / 'check_rtc_foreground_vm.ps1'
        self.assertTrue(script.is_file(), 'missing read-only Hyper-V preflight')
        p = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive',
                            '-File', str(script)], capture_output=True, timeout=25)
        self.assertIn(p.returncode, (2, 3), p.stderr)
        status = json.loads(p.stdout)
        self.assertEqual(status['vm_id'], '82b70059-9ba4-49e8-b32c-4c222f190365')
        self.assertFalse(status['armed'])
        if status['vm_state'] == 'Off' and not status['switch_connections'] and not status['guest_copy_enabled'] and not status['console_clients']:
            self.assertEqual(status['reason'], 'GUEST_OFF')

    def test_private_station_cannot_satisfy_native_input_preflight(self):
        script = HERE / 'check_rtc_foreground_desktop.py'
        self.assertTrue(script.is_file(), 'missing native desktop read-only probe')
        p = subprocess.run([sys.executable, '-B', str(script), '--private-control'],
                           capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)
        self.assertTrue(result['station'].startswith('RTCForeground-'))
        self.assertEqual(result['thread_desktop'], 'Probe')
        self.assertIsNone(result['input_desktop'])
        self.assertFalse(result['interactive_console'])
        self.assertFalse(result['armed'])


if __name__ == '__main__':
    unittest.main()
