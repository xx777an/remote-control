import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, 'argv', ['native_stream.py']):
    stream = importlib.import_module('native_stream')


class StreamSwitch(unittest.TestCase):
    def test_switch_replaces_encoder_and_generation_without_exiting_service(self):
        with TemporaryDirectory() as td:
            path = Path(td) / 'output.txt'
            path.write_text('0')
            old_feed = stream.Feed()
            old_feed.push(90000, bytes([0, 0, 0, 1, 0x67, 0x42]))
            events = []
            listener = lambda pts, au: events.append((pts, au))
            initial_client = ('127.0.0.1', 12345)
            clients = {initial_client: 1}

            def stop():
                events.append(('stop', stream.a.output))
                old_feed.finish()

            def start():
                events.append(('start', stream.a.output))
                stream.feed.push(0, b'first-frame')

            with patch.multiple(stream, feed=old_feed, EPOCH=123, _udp_frame=999,
                                udp_clients=clients, udp_params_left={initial_client: 1},
                                udp_need_params=set(), udp_publish=listener,
                                stop_encoder=stop, start_encoder=start, create=True), \
                 patch.multiple(stream.a, output=0, output_file=str(path)):
                stream.switch_capture(1)
                self.assertEqual(events, [('stop', 0), ('start', 1), (0, b'first-frame')])
                self.assertNotEqual(stream.EPOCH, 123)
                self.assertEqual(stream._udp_frame, 0)
                self.assertEqual(stream.feed.params, b'')
                self.assertTrue(old_feed.done)
                self.assertIs(stream.udp_clients, clients)
                self.assertEqual(stream.udp_need_params, {initial_client})
                self.assertEqual(path.read_text(), '1')


if __name__ == '__main__':
    unittest.main()
