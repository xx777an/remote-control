import unittest
import json
import rtc_android_gateway as ag


class QualityTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.g = ag.Gateway.__new__(ag.Gateway)
        self.g.current_output = 0
        self.g.fps = 60
        self.g.rate = 12000
        self.g.quality_kind = 'custom'
        self.g.original_modes = {}
        self.calls = []
        async def get(port, path):
            self.calls.append(path)
            if path == '/display-tabs': return b'0 0 1'
            if path == '/display-modes': return b'3840x2160@60 current\n1920x1080@60\n1920x1080@120'
            if path == '/display-scale': return b'{"ok":true,"current":125,"options":[100,125,150]}'
            if path.startswith('/kbps?k='):
                return json.dumps(dict(ok=True, kbps=int(path.split('=')[1]))).encode()
            raise AssertionError(path)
        self.g.http_get = get

    async def test_auto(self):
        self.assertTrue(hasattr(self.g, 'quality'))
        result = await self.g.quality(1, '0 auto')
        self.assertEqual((result['rate'], result['kind']), (30000, 'auto'))
        self.assertIn('/kbps?k=30000', self.calls)
        self.assertEqual(result['current'], [3840,2160,60])
        self.assertEqual(result['scale'], 125)

    async def test_bitrate(self):
        for v in [1, 16, 300]:
            r = await self.g.quality(1, '0 custom %d' % v)
            self.assertTrue(r['ok'])
            self.assertEqual(r['rate'], v*1000)
        for name, v in [('original',30), ('ultra',14), ('hd',8), ('low',2)]:
            r = await self.g.quality(1, '0 '+name)
            self.assertEqual(r['rate'], v*1000)
            self.assertEqual((await self.g.quality(1,'0 get'))['kind'], name)

    async def test_reject(self):
        for cmd in ['0 custom 0', '0 custom 301', '0 custom 8&k=9', '1 hd', '0 mode 640 480 60', '0 scale 200']:
            self.assertFalse((await self.g.quality(1, cmd))['ok'])
        self.assertFalse(any('?' in x for x in self.calls))

    async def test_mode_and_scale(self):
        old = self.g.http_get
        async def changed(port, path):
            self.calls.append(path)
            if path == '/display-mode?w=1920&h=1080&hz=120' or path == '/display-scale?pct=150':
                return b'{"ok":true}'
            if path == '/display-modes' and '/display-mode?w=1920&h=1080&hz=120' in self.calls:
                return b'3840x2160@60\n1920x1080@120 current'
            if path == '/display-scale' and '/display-scale?pct=150' in self.calls:
                return b'{"current":150,"options":[100,125,150]}'
            return await old(port, path)
        self.g.http_get = changed
        await self.g.quality(1,'0 auto')
        r = await self.g.quality(1,'0 mode 1920 1080 120')
        self.assertTrue(r['ok'])
        self.assertEqual(r['original'], [3840,2160,60])
        self.assertEqual(r['current'], [1920,1080,120])
        self.assertEqual(r['rate'], 8000)
        self.assertEqual((await self.g.quality(1,'0 scale 150'))['scale'], 150)

    async def test_stream_fps(self):
        old = self.g.http_get
        async def get(port,path):
            if path.startswith('/stream-profile?'):
                self.calls.append(path)
                return b'{"ok":true,"fps":30,"kbps":16000}'
            return await old(port,path)
        self.g.http_get=get
        await self.g.quality(1,'0 auto')
        r=await self.g.quality(1,'0 fps 30')
        self.assertTrue(r['ok'])
        self.assertIn('/stream-profile?fps=30&k=16000',self.calls)
        self.assertEqual(r['fps'],30)
        self.assertEqual(r['current'],[3840,2160,60])
        for n in ('0','999','-30','60&k=1'):
            self.assertFalse((await self.g.quality(1,'0 fps '+n))['ok'])

    async def test_congestion_respects_target_and_fixed_rate(self):
        await self.g.quality(1,'0 auto')
        r=await self.g.quality(1,'0 adapt 22000')
        self.assertTrue(r['ok'])
        self.assertEqual((r['rate'],r['fps'],r['kind']), (22000,60,'auto'))
        self.assertEqual((await self.g.quality(1,'0 get'))['rate'],22000)
        await self.g.quality(1,'0 hd')
        self.assertFalse((await self.g.quality(1,'0 adapt 4000'))['ok'])
        self.assertEqual(self.g.rate,8000)

    async def test_phone_display(self):
        old=self.g.http_get
        async def get(port,path):
            if path.startswith('/virtual-display?action=create'):
                self.calls.append(path)
                return b'{"ok":true,"output":1,"created":true,"vdd_index":0}'
            if path.startswith('/virtual-display?action=remove'):
                self.calls.append(path)
                return b'{"ok":true}'
            if path=='/output?n=0':return b'{"output":0}'
            if self.g.current_output==1:
                if path=='/display-tabs':return b'1 0 1'
                if path=='/display-modes':return b'2670x1200@144 current'
            return await old(port,path)
        self.g.http_get=get
        r=await self.g.quality(1,'0 phone 2670 1200')
        self.assertTrue(r['ok'])
        self.assertTrue(r['virtual'])
        self.assertEqual(r['current'][:2],[2670,1200])
        self.assertEqual(r['output'],1)
        r=await self.g.quality(1,'1 host')
        self.assertEqual(r['output'],0)
        self.assertFalse(r['virtual'])
        self.assertEqual(sum('action=remove' in x for x in self.calls),1)
