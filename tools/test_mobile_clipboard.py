import ast
import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rtc_mobile_console as mc


class FrameTests(unittest.TestCase):
    def test_text_roundtrip_unicode(self):
        text = '中文剪贴板🙂\r\n第二行'
        packet = mc.pack(mc.TEXT, text.encode('utf-8'))
        kind, size = mc.FRAME.unpack(packet[:mc.FRAME.size])
        self.assertEqual((kind, size), (mc.TEXT, len(text.encode('utf-8'))))
        self.assertEqual(packet[mc.FRAME.size:].decode('utf-8'), text)
        self.assertTrue(mc.valid_text(text))

    def test_heartbeat_and_empty(self):
        for kind in (mc.HEARTBEAT, mc.REQUEST, mc.EMPTY):
            packet = mc.pack(kind)
            self.assertEqual(mc.FRAME.unpack(packet[:5]), (kind, 0))
            self.assertEqual(len(packet), 5)

    def test_reject_body_for_control(self):
        with self.assertRaises(ValueError):
            mc.pack(mc.HEARTBEAT, b'x')

    def test_limit_and_invalid_text(self):
        self.assertTrue(mc.valid_text('a' * mc.MAX_TEXT))
        self.assertFalse(mc.valid_text('a' * (mc.MAX_TEXT + 1)))
        self.assertFalse(mc.valid_text(''))
        self.assertFalse(mc.valid_text('a\x00b'))
        self.assertFalse(mc.valid_text(None))
        self.assertFalse(mc.valid_text(123))
        self.assertTrue(mc.valid_text('a' * (mc.MAX_TEXT // 2) + '中'))  # 1,048,576 bytes? Chinese=3
        self.assertFalse(mc.valid_text('a' * (mc.MAX_TEXT - 2) + '中'))

    def test_oversize_body(self):
        with self.assertRaises(ValueError):
            mc.pack(mc.TEXT, b'a' * (mc.MAX_TEXT + 1))

    def test_gateway_clip_isolated(self):
        src = Path(__file__).with_name('rtc_android_gateway.py').read_text('utf8')
        tree = ast.parse(src)
        handle = None
        channel = None
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'handle':
                handle = node
            if isinstance(node, ast.AsyncFunctionDef) and node.name == 'open_console_channel':
                channel = node
        self.assertIsNotNone(handle); self.assertIsNotNone(channel)
        text = ast.unparse(channel)
        self.assertIn('spawn_console', text)
        self.assertIn('to_thread', text)
        clip_branch = None
        for node in ast.walk(handle):
            if isinstance(node, ast.If) and ast.unparse(node.test).startswith("op == 'CLIP'"):
                clip_branch = node
        self.assertIsNotNone(clip_branch)
        text = ast.unparse(clip_branch)
        self.assertIn("open_console_channel('clip')", text)
        self.assertNotIn('ensure_engine', text)
        self.assertNotIn('session_begin', text)
        self.assertIn("'clipboard channel opened'", src)


if __name__ == '__main__':
    unittest.main()
