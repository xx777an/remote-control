import unittest
from rtc_audio import audio_setting

class AudioControl(unittest.TestCase):
    def test_settings_are_bounded_and_mute_preserves_level(self):
        self.assertEqual(audio_setting(b'1 40'), (True, 40))
        self.assertEqual(audio_setting(b'0 100'), (False, 100))
        for data in (b'2 40', b'0 -1', b'0 101', b'0 40 junk', b'0 4.5', b'x 0'):
            self.assertIsNone(audio_setting(data), data)
