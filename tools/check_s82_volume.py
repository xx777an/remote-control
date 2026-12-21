"""Read back real Windows session gain on the dedicated playback child only."""
from pathlib import Path
import subprocess as sp
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
PLAYER=ROOT/'tmp/ffplay-s81.exe'
GAIN=ROOT/'tmp/rtc_audio_volume.exe'

def main():
    with tempfile.TemporaryDirectory(prefix='rtc-s82-') as tmp:
        wav=str(Path(tmp)/'quiet.wav')
        sp.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','sine=frequency=613:sample_rate=48000','-t','12','-af','volume=0.08',wav],check=True,timeout=10)
        p=sp.Popen([str(PLAYER),'-nodisp','-autoexit','-loglevel','error',wav],stdin=sp.DEVNULL)
        try:
            for mute, level in ((0,100),(0,25),(1,25),(0,25),(0,75),(0,100)):
                for _ in range(15):
                    rc=sp.run([str(GAIN),str(p.pid),str(mute),str(level)],check=False,timeout=3).returncode
                    if rc==0:
                        print(f'SESSION_READBACK mute={mute} volume={level}',flush=True)
                        break
                    if rc!=3 or p.poll() is not None:
                        raise RuntimeError((rc,p.poll()))
                    time.sleep(.15)
                else:
                    raise RuntimeError('playback session unavailable')
            assert p.wait(timeout=16)==0
            print('CONTINUOUS_PLAYER_EXIT=0')
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

if __name__=='__main__':
    main()
