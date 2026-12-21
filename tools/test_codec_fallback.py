import io, subprocess, unittest
from pathlib import Path

class CodecFallback(unittest.TestCase):
    def test_real_software_frames_survive_transport(self):
        import codec_fallback as c
        ff = Path('C:/rtc-numeric/RemoteClientLanTrial/features/ffmpeg.exe')
        cmd = c.command(ff, 'libx264', ['-f','lavfi','-i','testsrc2=size=320x180:rate=15'], 15, 1000, .8)
        buf = subprocess.check_output(cmd)
        aus = list(c.units(io.BytesIO(buf), block=7))
        self.assertEqual(len(aus),12)
        self.assertTrue(c.is_idr(aus[0]))
        decoded=subprocess.run([str(ff),'-loglevel','error','-f','h264','-i','pipe:0','-f','framemd5','pipe:1'],input=b''.join(aus),capture_output=True,check=True)
        self.assertEqual(sum(x.startswith(b'0,') for x in decoded.stdout.splitlines()),12)

    def test_desktop_input_is_bounded_to_one_screen(self):
        import codec_fallback as c
        a=c.desktop((-1920,200,1920,1080),30)
        self.assertIn('-1920',a); self.assertIn('1920x1080',a)
        for rect in [None,(0,0,0,1080),(0,0,20000,1080)]:
            with self.assertRaises(ValueError): c.desktop(rect,30)
