import concurrent.futures
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from lan_auto_identity import configure, device_code, operator, read_private, write_private


class AutomaticIdentity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='auto-identity-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def profile(self, name):
        p = self.root / name
        p.mkdir()
        return p

    def test_independent_profiles_and_restarts_use_their_own_tls_identity(self):
        profiles = [self.profile(n) for n in ('one', 'two', 'three')]
        results = [configure(p, '127.0.0.1') for p in profiles]
        self.assertEqual(len({code for code, _ in results}), 3)
        self.assertEqual(len({path for _, path in results}), 3)
        for profile, (code, path) in zip(profiles, results):
            self.assertEqual(configure(profile, '127.0.0.1'), (code, path))
            cfg = json.loads(path.read_text(encoding='ascii'))
            self.assertEqual(cfg['device_code'], code)
            self.assertEqual(cfg['listen'], {'address': '127.0.0.1', 'port': 0})
            self.assertTrue(cfg['auto'])
            self.assertFalse(cfg['peers'])
            self.assertIsNone(cfg['channels'])
            cert, key = (path.parent / cfg['tls'][k] for k in ('cert', 'key'))
            self.assertEqual(code, device_code(x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(serialization.Encoding.DER)))
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)

    def test_address_change_does_not_change_identity(self):
        profile = self.profile('dhcp')
        before, first = configure(profile, '192.168.90.17')
        after, second = configure(profile, '192.168.90.19')
        self.assertEqual(before, after)
        self.assertNotEqual(first, second)
        self.assertEqual(json.loads(first.read_text())['listen']['address'], '192.168.90.17')
        self.assertEqual(json.loads(second.read_text())['listen']['address'], '192.168.90.19')

    def test_private_reader_checks_owner_on_open_handle(self):
        path = self.root / 'private.bin'
        sid = operator()
        data = bytes([0, 255, 18, 71])
        write_private(path, data, sid)
        with patch('lan_auto_identity.ws.GetNamedSecurityInfo', side_effect=AssertionError('check the file handle, not its name')):
            self.assertEqual(read_private(path, sid), data)

    def test_private_reader_rejects_ordinary_file_and_preserves_missing(self):
        path = self.root / 'ordinary.bin'
        sid = operator()
        with self.assertRaises(FileNotFoundError):
            read_private(path, sid)
        path.write_bytes(b'ordinary fixture')
        with self.assertRaisesRegex(ValueError, 'owner/SYSTEM-only'):
            read_private(path, sid)

    def test_production_numeric_config_is_validated_before_decoding(self):
        from lan_backend import load_config
        _, path = configure(self.profile('cfg'), '127.0.0.1', numeric=True)
        path.unlink()
        path.write_bytes(b'not a JSON config')
        with self.assertRaisesRegex(ValueError, 'owner/SYSTEM-only'):
            load_config(path)

    def test_corrupt_identity_fails_closed_instead_of_changing_code(self):
        profile = self.profile('damaged')
        _, cfg = configure(profile, '127.0.0.1')
        key = cfg.parent / json.loads(cfg.read_text())['tls']['key']
        key.write_bytes(b'broken fixture identity')
        with self.assertRaises(ValueError):
            configure(profile, '127.0.0.1')
        self.assertEqual(key.read_bytes(), b'broken fixture identity')

    def test_no_wildcard_or_public_binding(self):
        profile = self.profile('scope')
        for ip in ('0.0.0.0', '203.0.113.11', '169.254.3.1', '::1'):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                configure(profile, ip)
        self.assertEqual(list(profile.iterdir()), [])

    def test_simultaneous_first_open_publishes_one_identity(self):
        profile = self.profile('race')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            got = list(pool.map(lambda _: configure(profile, '127.0.0.1'), range(8)))
        self.assertEqual(len(set(got)), 1)
        self.assertEqual(len(list(profile.iterdir())), 1)

    def test_numeric_locator_is_persisted_independent_of_the_key_and_interface(self):
        profile = self.profile('numeric')
        old_code, old_cfg = configure(profile, '127.0.0.1')
        with patch('lan_auto_identity.secrets.randbelow', return_value=12345678):
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                created = list(pool.map(lambda _: configure(profile, '127.0.0.1', numeric=True), range(8)))
        self.assertEqual(len(set(created)), 1)
        code, cfg = created[0]
        self.assertEqual(code, '012345678')
        self.assertNotEqual(cfg, old_cfg)
        with patch('lan_auto_identity.secrets.randbelow', side_effect=AssertionError('generated again')):
            moved, other_cfg = configure(profile, '192.168.90.17', numeric=True)
        self.assertEqual(code, moved)
        self.assertEqual(json.loads(cfg.read_text())['tls'], json.loads(other_cfg.read_text())['tls'])
        self.assertEqual(cfg.parent, old_cfg.parent)
        self.assertEqual(configure(profile, '127.0.0.1'), (old_code, old_cfg))
        # Numeric-only configuration must not silently open the old auth protocol.
        from lan_backend import load_config
        with self.assertRaises(ValueError):
            load_config(cfg)
