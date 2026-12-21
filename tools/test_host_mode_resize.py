"""Exercise the real warm worker and S32 pump, without capture, ports or a display."""
from pathlib import Path
import os, struct, sys, tempfile, time, unittest
from types import SimpleNamespace
from unittest.mock import patch
with patch.object(sys, 'argv', ['native_stream']):
    import native_stream as b
from warm_route import Worker

# The first fake encoder writes a complete IDR then reports the native resize status.
# Its replacement starts at PTS zero, exactly as a fresh vplenc child would.
CHILD = """import sys, struct
from pathlib import Path
root=Path(sys.argv[1]); marker=root/'starts'
n=int(marker.read_text())+1 if marker.exists() else 1
marker.write_text(str(n))
size = b'1080' if n==1 else b'2160'
au=b'\\0\\0\\1g'+size+b'\\0\\0\\1hPPS'+b'\\0\\0\\1e'+size
sys.stderr.buffer.write(struct.pack('<IQQ',len(au),100 if n==1 else 0,0)+au)
sys.exit(int(sys.argv[2]) if n==1 else 0)
"""
class WorkerResize(unittest.TestCase):
    def run_child(self, code):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            root=Path(tmp); child=root/'fake.py'; child.write_text(CHILD)
            args=SimpleNamespace(output_file=str(root/'output'), cursor_port=0, pointer_file='', trial_warm_http=True, seconds=60)
            with patch.multiple(b, a=args, VPL=root, logpath=str(root/'log'), encoder_command=lambda n:[sys.executable,str(child),tmp,str(code)]):
                w=Worker(b, 0)
                try:
                    w.thread.join(6); self.assertFalse(w.thread.is_alive()); self.assertTrue(w.feed.done)
                    return int((root/'starts').read_text()), list(w.feed.aus), w.feed.params
                finally: w.close()
    def test_resize_reopens_on_same_feed(self):
        starts, frames, params=self.run_child(73)
        self.assertEqual(starts,2,'resize EOF killed the stream instead of reopening the encoder')
        self.assertEqual(len(frames),1,'old geometry must not prime a joining viewer')
        idx, pts, au=frames[0]; self.assertEqual(idx,1); self.assertGreater(pts,100)
        self.assertIn(b'2160',params); self.assertNotIn(b'1080',params); self.assertTrue(b.au_is_idr(au))
    def test_ordinary_error_is_terminal(self): self.assertEqual(self.run_child(3)[0],1)
if __name__=='__main__': unittest.main()
