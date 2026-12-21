from pathlib import Path
import tempfile
import unittest

import deploy_s72_trial as deploy


class BundleContract(unittest.TestCase):
    def test_both_roles_ship_same_resolver(self):
        self.assertIn('resolve.exe', deploy.BUNDLE_HELPERS)
        self.assertIn('check_s72_bundle.py', deploy.NAMES)

    def test_isolated_controller_runtime_rejects_missing_resolver(self):
        from check_s72_bundle import check_controller
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = root / 'session.json'
            cfg.write_text('{"drop":true,"drop_shell":"resolve.exe"}', encoding='ascii')
            with self.assertRaisesRegex(ValueError, 'missing bundled resolver'):
                check_controller(cfg)
            cfg.write_text('{"drop":true,"drop_shell":"../resolve.exe"}', encoding='ascii')
            with self.assertRaisesRegex(ValueError, 'expected bundled resolver'):
                check_controller(cfg)
