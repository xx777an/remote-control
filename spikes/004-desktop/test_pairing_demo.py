import tkinter as tk
import tempfile
import unittest
from pathlib import Path

from pairing_demo import Demo, PairingView


class PairingDemoTests(unittest.TestCase):
    def test_explicit_approval_reconnect_and_revoke(self):
        with tempfile.TemporaryDirectory() as work:
            root = tk.Tk()
            root.withdraw()
            try:
                view = PairingView(root, Demo(Path(work) / 'pairing.sqlite'))
                self.assertEqual(view.status['text'], '未授权：已拒绝连接')
                self.assertEqual(str(view.approve['state']), 'normal')
                view.approve.invoke()
                self.assertEqual(view.status['text'], '已连接：只看')
                view.control.invoke()
                self.assertEqual(view.status['text'], '控制已拒绝：当前权限为只看')
                view.reconnect.invoke()
                self.assertEqual(view.status['text'], '已重连：只看')
                view.revoke.invoke()
                self.assertEqual(view.status['text'], '已撤权：连接断开，旧设备不能重连')
                self.assertEqual(view.video['text'], '')
                self.assertEqual(str(view.reconnect['state']), 'disabled')
            finally:
                root.destroy()
