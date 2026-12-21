import tempfile
import unittest
from pathlib import Path

from device_registry import DeviceRegistry, ONLINE_SECONDS


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'devices.sqlite'
        self.now = 1_000.0
        self.registry = DeviceRegistry(self.path, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_devices_survive_reopen_with_names_and_scopes(self):
        first = self.registry.add('办公室-147', b'key-one', control=True)
        second = self.registry.add('家里-笔记本', b'key-two')
        reopened = DeviceRegistry(self.path, clock=lambda: self.now)
        names = {device.name: device.scope for device in reopened.devices()}
        self.assertEqual(names, {'办公室-147': 'control', '家里-笔记本': 'view'})
        self.assertEqual({d.id for d in reopened.devices()}, {first, second})

    def test_online_state_follows_last_seen_and_sorts_online_first(self):
        offline = self.registry.add('BBB-offline', b'k1', seen=self.now - ONLINE_SECONDS - 5)
        online = self.registry.add('aaa-online', b'k2', seen=self.now - 10)
        devices = self.registry.devices()
        self.assertEqual([d.id for d in devices], [online, offline])
        self.assertTrue(self.registry.online(devices[0]))
        self.assertFalse(self.registry.online(devices[1]))

    def test_connect_returns_fresh_lease_and_updates_last_seen(self):
        device = self.registry.add('147', b'k', seen=self.now - 500)
        lease = self.registry.connect(device)
        self.assertIsNotNone(lease)
        self.assertTrue(self.registry.alive(lease))
        self.assertTrue(self.registry.online(self.registry.devices()[0]))

    def test_view_only_device_cannot_connect_with_control(self):
        device = self.registry.add('只读设备', b'k')
        self.assertIsNone(self.registry.connect(device, scope='control'))
        self.assertIsNotNone(self.registry.connect(device, scope='view'))

    def test_revoke_blocks_reconnect_and_kills_existing_lease(self):
        device = self.registry.add('撤权设备', b'k', control=True)
        lease = self.registry.connect(device, scope='control')
        self.registry.revoke(device)
        self.assertFalse(self.registry.alive(lease))
        self.assertIsNone(self.registry.connect(device))
        self.assertTrue(all(d.revoked for d in self.registry.devices()))

    def test_scope_downgrade_invalidates_previous_control_lease(self):
        device = self.registry.add('降级设备', b'k', control=True)
        lease = self.registry.connect(device, scope='control')
        self.registry.set_scope(device, control=False)
        self.assertFalse(self.registry.alive(lease))
        self.assertIsNone(self.registry.connect(device, scope='control'))
        self.assertIsNotNone(self.registry.connect(device, scope='view'))

    def test_rename_rejects_empty_or_multiline_and_keeps_revoked_out(self):
        device = self.registry.add('原名', b'k')
        self.registry.rename(device, '新名字')
        self.assertEqual(self.registry.devices()[0].name, '新名字')
        for bad in ('', '   ', 'a\nb', 'x' * 49):
            with self.assertRaises(ValueError):
                self.registry.rename(device, bad)
        self.registry.revoke(device)
        with self.assertRaises(LookupError):
            self.registry.rename(device, '撤权后改名')

    def test_duplicate_names_stay_distinct_entries(self):
        self.registry.add('同名', b'k1')
        self.registry.add('同名', b'k2')
        self.assertEqual(len(self.registry.devices()), 2)


if __name__ == '__main__':
    unittest.main()
