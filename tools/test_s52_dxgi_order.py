import unittest
from unittest.mock import patch
import input_server as sink


class DisplayOrder(unittest.TestCase):
    def test_existing_input_connection_uses_new_output_without_waiting_for_poll(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'output.txt'
            path.write_text('0')
            with patch.object(sink, 'output_rect', side_effect=lambda i: {0: (0, 0, 1920, 1080),
                              1: (-1920, 0, 1920, 1080)}.get(i)), \
                 patch.object(sink.user32, 'SetCursorPos') as move:
                route = sink.make_screen_handler(path)
                state = {'move': 0, 'bad': 0}
                route('p 5000 5000', state)
                move.assert_called_with(959, 539)
                path.write_text('1')
                route('p 5000 5000', state)
                move.assert_called_with(-961, 539)
                path.write_text('7')
                route('p 5000 5000', state)
                self.assertEqual(move.call_count, 2)

    def test_left_display_does_not_renumber_primary(self):
        primary = (0, 0, 1920, 1080)
        left = (-1920, 0, 1920, 1080)
        with patch.object(sink, 'dxgi_output_rect', side_effect=lambda i: {0: primary, 1: left}.get(i), create=True):
            self.assertEqual(sink.output_rect(0), primary)
            self.assertEqual(sink.output_rect(1), left)
            self.assertIsNone(sink.output_rect(2))

if __name__ == '__main__':
    unittest.main()
