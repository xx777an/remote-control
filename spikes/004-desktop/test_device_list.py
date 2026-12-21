import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from device_list import DeviceList
from device_registry import DeviceRegistry


class DeviceListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = 5_000.0
        self.registry = DeviceRegistry(Path(self.tmp.name) / 'list.sqlite', clock=lambda: self.now)
        self.online_id = self.registry.add('147kf-59', b'k1', control=True, seen=self.now)
        self.offline_id = self.registry.add('旧笔记本', b'k2', seen=0)
        self.root = tk.Tk()
        self.view = DeviceList(self.root, self.registry)
        self.root.update()

    def tearDown(self):
        self.root.destroy()
        self.tmp.cleanup()

    def row(self, device_id):
        return tuple(str(value) for value in self.view.tree.item(device_id.hex, 'values'))

    def select(self, device_id):
        self.view.tree.selection_set(device_id.hex)
        self.root.update()
        self.view.refresh_buttons()
        self.root.update()

    def test_rows_show_state_and_scope_online_first(self):
        rows = self.view.tree.get_children()
        self.assertEqual(rows[0], self.online_id.hex)
        self.assertEqual(self.row(self.online_id), ('147kf-59', '在线', 'control'))
        self.assertEqual(self.row(self.offline_id), ('旧笔记本', '离线', 'view'))

    def test_buttons_require_a_selection(self):
        self.view.tree.selection_remove(*self.view.tree.selection())
        self.view.refresh_buttons()
        self.assertIn('disabled', self.view.connect_button.state())
        self.select(self.online_id)
        self.assertNotIn('disabled', self.view.connect_button.state())

    def test_connect_updates_status_and_lease(self):
        self.select(self.online_id)
        self.view.connect()
        self.root.update()
        self.assertIn('已连接', self.view.status.get())
        self.assertIsNotNone(self.view.lease)
        self.assertTrue(self.registry.alive(self.view.lease))

    def test_revoke_marks_row_and_blocks_controls(self):
        self.select(self.online_id)
        self.view.revoke()
        self.root.update()
        self.assertIn('已撤权', self.view.status.get())
        self.assertEqual(self.row(self.online_id)[1], '已撤权')
        self.select(self.online_id)
        self.assertIn('disabled', self.view.connect_button.state())
        self.assertIsNone(self.registry.connect(self.online_id))

    def test_rename_applies_selected_name(self):
        self.select(self.offline_id)
        self.view.name_entry.insert(0, '安楠的笔记本')
        self.view.rename()
        self.root.update()
        self.assertEqual(self.row(self.offline_id)[0], '安楠的笔记本')

    def test_rename_rejects_blank(self):
        self.select(self.offline_id)
        self.view.name_entry.delete(0, 'end')
        self.view.rename()
        self.assertEqual(self.view.status.get(), '名字不能为空')


if __name__ == '__main__':
    unittest.main()
