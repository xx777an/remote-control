import sys, time, threading, http.client, asyncio, traceback
from pathlib import Path
LOG=r'C:\rtc-numeric\probe3.log'
def log(*a):
    with open(LOG,'a',encoding='utf8') as f: f.write(' '.join(str(x) for x in a)+chr(10))
open(LOG,'w').write('')
try:
    root=Path(r'C:\rtc-numeric\RemoteClientLanTrial')
    sys.path.insert(0,str(root))
    from lan_engine import ManagedEngine
    def call(port,path,timeout=5):
        c=http.client.HTTPConnection('127.0.0.1',port,timeout=timeout);c.request('GET',path);r=c.getresponse();b=r.read();c.close();return r.status,b
    async def main():
        e=ManagedEngine(root/'engine/tools', root/'viewer/vplenc-combined.exe', seconds=30)
        try:
            ports=await e.start(); hp,inp,cp=ports; log('ports',ports)
            log('tabs0', await asyncio.to_thread(call,hp,'/display-tabs'))
            st,w=await asyncio.to_thread(call,hp,'/warm-status'); log('status0',w.decode('utf8','ignore'))
            # keep initial live consumer like viewer
            stop=[False]
            def live():
                try:
                    c=http.client.HTTPConnection('127.0.0.1',hp,timeout=5);c.request('GET','/live');r=c.getresponse()
                    while not stop[0]:
                        d=r.read1(65536)
                        if not d: break
                except Exception as ex: log('live1 exc',repr(ex))
            threading.Thread(target=live,daemon=True).start()
            await asyncio.sleep(1.0)
            log('add', (await asyncio.to_thread(call,hp,'/virtual-display?action=add',15))[1][:120])
            await asyncio.sleep(8.0)
            st,w=await asyncio.to_thread(call,hp,'/warm-status'); log('status_added',w.decode('utf8','ignore'))
            # new viewer joining like reconnect: must get a keyframe quickly
            got=bytearray(); t0=time.time()
            try:
                c=http.client.HTTPConnection('127.0.0.1',hp,timeout=4);c.request('GET','/live');r=c.getresponse()
                while time.time()-t0<3.0 and len(got)<200000:
                    d=r.read1(65536)
                    if not d: break
                    got.extend(d)
                c.close()
            except Exception as ex: log('live2 exc',repr(ex))
            log('newlive bytes',len(got),'secs',round(time.time()-t0,2),'head',bytes(got[:24]).hex())
            try: await asyncio.to_thread(call,hp,'/virtual-display?action=remove',15)
            except Exception: pass
            stop[0]=True
        finally:
            try: e.close()
            except Exception as ex: log('close err',repr(ex))
    asyncio.run(main())
except Exception:
    log('FATAL', traceback.format_exc())