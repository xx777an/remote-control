import asyncio, os, sys, time, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'spikes'/'windows-client-lan'))
import rtc_directory as directory, rtc_relay as relay

class MobileTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.key=os.urandom(32)
        self.code='123456789'
        self.hub=relay.Relay(self.key)
        self.server=await asyncio.start_server(self.hub.handle,'127.0.0.1',0)
        self.addAsyncCleanup(self.shutdown)
    async def shutdown(self):
        self.server.close(); await self.server.wait_closed()
    async def join(self,role):
        r,w=await asyncio.open_connection(*self.server.sockets[0].getsockname())
        self.addCleanup(w.close)
        w.write((role+' '+self.code+' '+directory.mobile_ticket(self.key,self.code,role)+'\n').encode())
        return r,w
    async def test_pair_mobile_only(self):
        a,b=await self.join('MHOST')
        c,d=await self.join('MDIAL')
        self.assertEqual(await asyncio.wait_for(c.readline(),2),b'OK\n')
        self.assertEqual(await asyncio.wait_for(a.readline(),2),b'GO\n')
        d.write(b'hello');self.assertEqual(await asyncio.wait_for(a.readexactly(5),1),b'hello')
        b.write(b'world');self.assertEqual(await asyncio.wait_for(c.readexactly(5),1),b'world')
        self.assertFalse(self.hub.idle_hosts)
        d.close();self.assertFalse(await asyncio.wait_for(a.read(),1))
    def test_bound_expiring_single_use(self):
        a=directory.mobile_ticket(self.key,self.code,'MDIAL')
        use=self.hub.accept_mobile
        self.assertFalse(use('MHOST',self.code,a))
        self.assertFalse(use('MDIAL','987654321',a))
        self.assertTrue(use('MDIAL',self.code,a))
        self.assertFalse(use('MDIAL',self.code,a))
        self.assertFalse(use('MDIAL',self.code,directory.mobile_ticket(self.key,self.code,'MDIAL',time.time()-120)))

    def test_binding(self):
        import rtc_android_gateway as gw
        body=relay.mobile_binding(self.key,'192.0.2.1',45678,os.urandom(12))
        self.assertEqual(gw.mobile_endpoint(self.key,body),('192.0.2.1',45678))
        self.assertIsNone(gw.mobile_endpoint(self.key,body[:-1]))
    def test_limits(self):
        import rtc_android_gateway as gw
        g=gw.Attempts()
        for _ in range(5): g.failed(100)
        self.assertTrue(g.blocked(105))
        self.assertFalse(g.blocked(1000))

    async def test_loss_repair(self):
        import rtc_android_gateway as gw
        import struct
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        class Writer:
            def __init__(self): self.data=[]
            def write(self,b): self.data.append(b)
            async def drain(self): pass
        class Wire:
            def __init__(self): self.sent=[]
            def sendto(self,b,d):self.sent.append(b)
            def close(self): pass
        writer=Writer();wire=Wire();key=os.urandom(32)
        route=gw.FastVideo(wire,('127.0.0.1',12345),key,writer)
        data=os.urandom(3300)
        await route.send(data)
        self.assertTrue(all(len(p)<=1200 for p in wire.sent))
        self.assertEqual(b''.join(AESGCM(key).decrypt(p[:12],p[12:],None) for p in wire.sent),data)
        self.assertEqual(b''.join(writer.data),struct.pack('!II',1,0))
        await route.repair(1)
        self.assertEqual(b''.join(writer.data)[8:],struct.pack('!II',1,len(data))+data)
        await route.send(b'next')
        self.assertTrue(b''.join(writer.data).endswith(struct.pack('!II',2,4)+b'next'))
