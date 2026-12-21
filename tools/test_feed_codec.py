import importlib
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, 'argv', ['native_stream.py']):
    stream = importlib.import_module('native_stream')


class FeedCodecDetection(unittest.TestCase):
    def test_h264_non_idr_with_ref_idc_2_is_not_hevc(self):
        # 0x41 is a normal H.264 non-IDR slice with nal_ref_idc=2. Its shifted
        # value looks like HEVC VPS type 32; after H.264 SPS/PPS it must stay H.264.
        feed = stream.Feed()
        feed.push(0, bytes([0, 0, 0, 1, 0x67, 0x42, 0x00, 0x1F,
                            0, 0, 0, 1, 0x68, 0xCE, 0x3C, 0x80,
                            0, 0, 0, 1, 0x65, 0x88, 0x84, 0x21,
                            0, 0, 0, 1, 0x41, 0x9A, 0x22, 0x11]))
        self.assertFalse(feed.hevc)
        self.assertIn(b'\x67', feed.params)
        self.assertIn(b'\x68', feed.params)

    def test_hevc_vps_sps_marks_hevc(self):
        feed = stream.Feed()
        feed.push(0, bytes([0, 0, 0, 1, 0x40, 0x01, 0x0C, 0x01,
                            0, 0, 0, 1, 0x42, 0x01, 0x01, 0x60,
                            0, 0, 0, 1, 0x44, 0x01, 0xC0]))
        self.assertTrue(feed.hevc)

    def test_single_hevc_like_nal_does_not_switch_codec(self):
        feed = stream.Feed()
        feed.push(0, bytes([0, 0, 0, 1, 0x41, 0x9A, 0x22, 0x11]))
        self.assertFalse(feed.hevc)


if __name__ == '__main__':
    unittest.main()
