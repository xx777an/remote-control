import json
from pathlib import Path
import subprocess
import sys
import unittest

class DxgiSmoke(unittest.TestCase):
    def test_interactive_capture_returns_resource_not_just_interface(self):
        p=subprocess.run([sys.executable,str(Path(__file__).with_name('probe_dxgi.py'))],capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        frame=json.loads(p.stdout)
        self.assertEqual(frame['kind'],'desktop-frame')
        self.assertGreater(frame['width'],0)
        self.assertGreater(frame['height'],0)
        self.assertGreater(frame['present_tick'],0)

    def test_missing_output_does_not_claim_frame(self):
        p=subprocess.run([sys.executable,str(Path(__file__).with_name('probe_dxgi.py')),'--output','999'],capture_output=True,text=True,timeout=15)
        self.assertNotEqual(p.returncode,0)
        self.assertEqual(json.loads(p.stdout)['stage'],'EnumOutputs')

if __name__=='__main__':unittest.main()
