"""Non-interactive safety checks for the visible candidate drop probe."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import check_lan_viewer_drop_queue as probe


class VisibleConsoleTests(unittest.TestCase):
    def test_console_requires_pinned_archive_not_an_arbitrary_executable(self):
        with self.assertRaises(SystemExit) as result:
            probe.arguments(['--xj-f-visible-console', 'viewer.exe', 'ffmpeg.exe'])
        self.assertEqual(result.exception.code, 2)

    def test_wrong_digest_is_refused_without_extracting_any_member(self):
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            root = Path(tmp)
            archive = root / 'wrong.zip'
            archive.write_bytes(b'wrong archive')
            with self.assertRaisesRegex(RuntimeError, 'archive SHA-256 mismatch'):
                probe.stage_archive(archive, root)
            self.assertEqual(list(root.iterdir()), [archive])

    def test_console_check_refuses_another_machine_before_desktop_calls(self):
        with patch.object(probe.socket, 'gethostname', return_value='not-xj-f'):
            with self.assertRaisesRegex(probe.ConsoleBlocked, 'local xj-f'):
                probe.console_state()

    def test_position_avoids_foreground_window_and_pointer(self):
        work = (0, 0, 1000, 800)
        foreground = (410, 0, 1000, 800)
        self.assertEqual(probe.safe_origin(work, foreground, (20, 20)), (16, 484))
        with self.assertRaisesRegex(probe.ConsoleBlocked, 'unobstructed'):
            probe.safe_origin(work, work, (0, 0))

    def test_default_remains_private(self):
        args = probe.arguments(['viewer.exe', 'ffmpeg.exe'])
        self.assertFalse(args.xj_f_visible_console)
        self.assertIsNone(args.archive)

    def test_backbuffer_asserts_geometry_not_exact_driver_colors(self):
        image = Image.new('RGB', probe.CLIENT, (16, 16, 16))
        image.paste((128, 128, 128), (0, 79, 320, 259))
        image.putpixel((60, 80), (129, 128, 128))
        self.assertEqual(probe.picture_rect(image, 38), (0, 79, 320, 259))
        with self.assertRaisesRegex(RuntimeError, 'picture footprint'):
            probe.picture_rect(image, 0)
        image.putpixel((60, 78), (128, 128, 128))
        with self.assertRaisesRegex(RuntimeError, 'picture footprint'):
            probe.picture_rect(image, 38)
