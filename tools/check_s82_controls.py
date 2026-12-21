"""Exercise actual viewer WndProc -> settings file -> Windows playback session."""
import asyncio
import os
from pathlib import Path
import subprocess as sp
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from check_title_stripe import U, root_windows, until
from check_s82_volume import ROOT, PLAYER, GAIN
from rtc_audio import stop, watch_controls

EXE=ROOT/'spikes/005-video/cpp/vpldec/bin-s82/ffdec_client.exe'

async def run(folder, exe=EXE, *, ffmpeg='ffmpeg', player_exe=PLAYER, gain=GAIN, silent=False):
    wav=str(folder/'tone.wav')
    h264=str(folder/'video.h264')
    source = 'anullsrc=r=48000:cl=stereo' if silent else 'sine=frequency=613:sample_rate=48000'
    sp.run([str(ffmpeg),'-v','error','-f','lavfi','-i',source,'-af','volume=0.08','-t','12',wav],check=True,timeout=10)
    sp.run([str(ffmpeg),'-v','error','-f','lavfi','-i','color=black:s=640x360:r=60','-t','8','-c:v','libx264','-g','30','-f','h264',h264],check=True,timeout=10)
    path=folder/'audio.control'
    with (folder/'viewer.log').open('wb') as log:
        viewer=await asyncio.create_subprocess_exec(str(exe),'--annexb',h264,'--seconds','16','--x','90','--y','85','--w','720','--h','480',stdout=log,stderr=log,env=dict(os.environ,RTC_AUDIO_CONTROLS=str(path)))
        player=None
        ctrl=None
        try:
            hwnd=await asyncio.to_thread(until,lambda:next((h for h,p in root_windows() if p==viewer.pid),None),'viewer window absent')
            player=await asyncio.create_subprocess_exec(str(player_exe),'-nodisp','-autoexit','-loglevel','error',wav,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            acks=asyncio.Queue()
            ctrl=asyncio.create_task(watch_controls(SimpleNamespace(audio_volume=str(gain)),player,path,acks.put_nowait))
            assert await asyncio.wait_for(acks.get(),5)==(False,100)
            for cmd,desired in ((0x6b19,(False,25)),(0x6a00,(True,25)),(0x6a00,(False,25)),(0x6b4b,(False,75)),(0x6b64,(False,100))):
                assert U.PostMessageW(hwnd,0x111,cmd,0)
                assert await asyncio.wait_for(acks.get(),2)==desired, desired
                print('WNDPROC_GAIN_READBACK',*desired,flush=True)
            assert await asyncio.wait_for(player.wait(),14)==0
        finally:
            if ctrl:
                ctrl.cancel()
                await asyncio.gather(ctrl,return_exceptions=True)
            await stop(player)
            if viewer.returncode is None and 'hwnd' in locals():
                U.PostMessageW(hwnd,0x10,0,0)
                try:
                    await asyncio.wait_for(viewer.wait(),2)
                except TimeoutError:
                    pass
            await stop(viewer)

if __name__=='__main__':
    with TemporaryDirectory(prefix='rtc-s82-wndproc-') as name:
        asyncio.run(run(Path(name), Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else EXE))
