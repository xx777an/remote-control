"""Smoke real authenticated daily audio; retain only packet/decoder counts."""
import asyncio
import array
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import clipboard_text as clip
import rtc_audio as audio

async def run(cfg):
    ctx=clip.tls_context(cfg)
    async def open_peer():
        r,w=await asyncio.wait_for(asyncio.open_connection(cfg.address,cfg.port,ssl=ctx,server_hostname=cfg.server_name),5)
        clip.verify_peer(w,cfg.peer_pin)
        return r,w
    async def request(token):
        r,w=await open_peer()
        w.write(audio.MODE+token)
        await w.drain()
        return r,w,await asyncio.wait_for(r.read(1),4)
    _,w,ready=await request(bytes(32))
    w.close()
    assert not ready, 'audio without viewer lease'
    r1,w1=await open_peer()
    w1.write(b'W')
    await w1.drain()
    assert await asyncio.wait_for(r1.readexactly(1),4)==b'3'
    token=await asyncio.wait_for(r1.readexactly(32),4)
    w1.write(clip.FILE_HELLO)
    await w1.drain()
    assert await asyncio.wait_for(r1.readexactly(len(clip.FILE_HELLO)),4)==clip.FILE_HELLO
    _,bad,ready=await request(bytes(32))
    bad.close()
    assert not ready, 'wrong token accepted'
    r,w,ready=await request(token)
    assert ready==audio.READY
    async def heartbeat():
        while True:
            w1.write(clip.HEADER.pack(0))
            await w1.drain()
            await asyncio.sleep(1)
    pulse=asyncio.create_task(heartbeat())
    try:
        stream=bytearray()
        page_count = 3002 if os.environ.get('RTC_AUDIO_LONG_CHECK') == '1' else 80
        started=asyncio.get_running_loop().time()
        for index in range(page_count):
            try:
                h=await asyncio.wait_for(r.readexactly(27),8)
            except (EOFError, TimeoutError) as err:
                raise RuntimeError(f'audio ended at page {index} after {asyncio.get_running_loop().time()-started:.2f}s; lease write open={not w1.is_closing()} heartbeat_done={pulse.done()}') from err
            assert h[:4]==b'OggS'
            seg=await r.readexactly(h[26])
            stream.extend(h+seg+await r.readexactly(sum(seg)))
        pulse.cancel()
        await asyncio.gather(pulse,return_exceptions=True)
        w1.close()
        await w1.wait_closed()
        eof=await asyncio.wait_for(r.read(),4)
        assert len(eof)<32768
        decoded=subprocess.run(['ffmpeg','-v','error','-xerror','-f','ogg','-i','pipe:0','-f','s16le','pipe:1'],input=stream,capture_output=True,timeout=10,check=True).stdout
        assert len(decoded)>100000
        if page_count > 80:
            pcm = array.array('h', decoded)
            blocksize = 480*2
            signal = [max(map(abs,pcm[i:i+blocksize])) > 200 for i in range(0,len(pcm)-blocksize,blocksize)]
            first = signal.index(True)
            last = len(signal)-1-signal[::-1].index(True)
            assert last-first > 2500, (first,last)
            gap=worst=0
            for item in signal[first:last+1]:
                gap = 0 if item else gap+1
                worst = max(gap,worst)
            assert worst <= 2, f'longest interior silence {worst*10} ms'
            print(f'TONE_SPAN_MS={(last-first)*10} MAX_INTERIOR_SILENCE_MS={worst*10}')
        print(f'AUTH_AUDIO_PAGES={page_count} DECODED_STEREO_FRAMES={len(decoded)//4} LEASE_REVOCATION_EOF=1')
    finally:
        pulse.cancel()
        await asyncio.gather(pulse,return_exceptions=True)
        w1.close()
        w.close()
        await w.wait_closed()

if __name__=='__main__':
    p=Path(__file__).with_name('session-s81.json')
    c=SimpleNamespace(**json.loads(p.read_text(encoding='utf-8')))
    c.mode='connect'
    for f in ('ca','cert','key'):
        setattr(c,f,str(p.parent/getattr(c,f)))
    asyncio.run(run(c))
