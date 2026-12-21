import asyncio
import ctypes as C
import struct
import unittest

import clipboard_text as clip
from check_clipboard_win32 import private_clipboard


def sample(width=3, height=-2):
    row = bytes.fromhex('0102f0 05a007 f8090a 000000')
    return (struct.pack('<IiiHHIIiiII', 40, width, height, 1, 24, 0, len(row)*2, 0, 0, 0, 0)
            + row + row[::-1])


class ImageWire(unittest.IsolatedAsyncioTestCase):
    async def test_image_followed_by_text_on_opted_in_wire(self):
        rd = asyncio.StreamReader()
        dib = sample()
        rd.feed_data(clip.frame(dib, images=True) + clip.frame('截图后文字 🚀'))
        self.assertEqual(await clip.read_frame(rd, images=True), dib)
        self.assertEqual(await clip.read_frame(rd, images=True), '截图后文字 🚀')

    async def test_invalid_or_disabled_image_is_rejected(self):
        for dib in (sample()[:-1], sample(900000), sample(height=0)):
            rd = asyncio.StreamReader()
            rd.feed_data(struct.pack('!I', len(dib)+2) + bytes([255, 73]) + dib)
            with self.assertRaises(clip.InvalidFrame):
                await clip.read_frame(rd, images=True)
        with self.assertRaises(clip.InvalidFrame):
            clip.frame(sample())


class ImageWin32(unittest.TestCase):
    def test_real_copy_and_remote_apply_are_byte_exact_and_do_not_echo(self):
        dib = sample()
        with private_clipboard(images=True) as w:
            self.assertTrue(w.open(w.hwnd))
            try:
                self.assertTrue(w.empty())
                self.assertTrue(w.put(8, w._memory(dib)))
            finally:
                w.close()
            self.assertEqual(w.poll(), dib)
            watcher = clip.WinClipboard(images=True)
            try:
                self.assertTrue(w.apply(dib))
                self.assertIsNone(watcher.poll())
                self.assertTrue(w.open(w.hwnd))
                try:
                    self.assertTrue(w.available(w.no_monitor))
                    handle = w.get(8)
                    ptr = w.lock(handle)
                    self.assertTrue(ptr)
                    try:
                        self.assertEqual(C.string_at(ptr, len(dib)), dib)
                    finally:
                        w.unlock(handle)
                finally:
                    w.close()
            finally:
                watcher.destroy(watcher.hwnd)
