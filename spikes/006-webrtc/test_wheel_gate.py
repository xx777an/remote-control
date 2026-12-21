"""Use the real gate and Win32 struct builder, but never inject OS input."""
import unittest
from unittest.mock import patch
from hands_input import Gate

class WheelGate(unittest.TestCase):
    def test_scroll_both_directions_then_type(self):
        g=Gate();g.start()
        with patch('remote_input._send') as send:
            for n,d in enumerate((-120,120),1):
                self.assertTrue(g.accept([n,[['w',d]]]))
                self.assertEqual(send.call_args.args[0][0].union.mi.mouseData,d & 0xffffffff)
            self.assertTrue(g.accept([3,[['k',65,1],['k',65,0]]]))
            self.assertEqual(send.call_count,4)

if __name__=='__main__':unittest.main()
