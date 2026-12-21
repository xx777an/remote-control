import hashlib, tempfile, unittest, os, time
from pathlib import Path
from rtc_mobile_files import Store, valid, BLOCK

class Files(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name);self.store=Store({'docs':self.root})
        self.key='ab'*16
    def go(self,op,path='docs',data=b'',**kw):
        return self.store.call(dict(op=op,path=path,**kw),data)
    def test_names(self):
        for n in ['','.', '..','x:ads','foo/1',r'a\b','CON.txt','com1','lpt9.a','ok.','end ','a\0','~rtc-x','x?']:
            with self.subTest(n=n):self.assertFalse(valid(n))
        self.assertTrue(valid('小米 15（图）.jpg'))
    def test_attributes(self):
        with self.assertRaises(PermissionError):self.store.path('docs')
        self.store=Store({'docs':self.root});self.assertEqual(self.store.path('docs',True),self.root.resolve())
        self.assertEqual(self.go('list')[0]['items'],[])
    def test_digest(self):
        self.root.joinpath('z').write_bytes(b'hello'*4000)
        self.assertEqual(self.go('digest','docs/z',stamp=self.go('list','docs',offset=0)[0]['items'][0]['stamp'])[0]['sha'],hashlib.sha256(b'hello'*4000).hexdigest())
    def test_zero(self):
        p='docs/e';kw=dict(id=self.key,size=0);self.go('begin',p,**kw);self.go('finish',p,sha=hashlib.sha256().hexdigest(),**kw);self.assertEqual((self.root/'e').stat().st_size,0)
    def test_escape(self):
        for p in ['docs/../x','docs//x',r'docs/C:\x','other','/docs','docs/abc:evil']:
            with self.assertRaises((ValueError,PermissionError)):self.go('list',p)
        for op in ['delete','move','mkdir']:
            with self.assertRaises((ValueError,PermissionError)):self.go(op,to='docs/d',confirm=True)
    def test_resume(self):
        p='docs/测试.bin';d=os.urandom(BLOCK+9);kw=dict(id=self.key,size=len(d))
        self.assertEqual(self.go('begin',p,**kw)[0]['offset'],0)
        self.go('put',p,d[:BLOCK],offset=0,**kw)
        self.assertFalse((self.root/'测试.bin').exists())
        self.assertEqual(self.go('begin',p,**kw)[0]['offset'],BLOCK)
        with self.assertRaises(ValueError):self.go('put',p,b'x',offset=0,**kw)
        self.go('put',p,d[BLOCK:],offset=BLOCK,**kw)
        with self.assertRaises(ValueError):self.go('finish',p,sha='0'*64,**kw)
        self.go('finish',p,sha=hashlib.sha256(d).hexdigest(),**kw)
        entry=self.go('list')[0]['items'][0];self.assertEqual(entry['size'],len(d))
        self.assertEqual(self.go('get',p,offset=BLOCK,stamp=entry['stamp'])[1],d[BLOCK:])
        with self.assertRaises(ValueError):self.go('get',p,offset=0,stamp='old')
        with self.assertRaises(FileExistsError):self.go('begin',p,**kw)
    def test_cancel(self):
        kw=dict(id=self.key,size=5);p='docs/q';self.go('begin',p,**kw);self.go('put',p,b'ab',offset=0,**kw)
        self.assertEqual(self.go('list')[0]['items'],[]);self.go('abort',p,**kw);self.assertFalse(list(self.root.iterdir()))
    def test_manage(self):
        self.go('mkdir','docs/目录');(self.root/'目录'/'x').write_bytes(b'01')
        self.go('copy','docs/目录/x',to='docs/b')
        with self.assertRaises(FileExistsError):self.go('move','docs/目录/x',to='docs/b')
        self.go('move','docs/b',to='docs/c');self.assertEqual((self.root/'c').read_bytes(),b'01')
        with self.assertRaises(PermissionError):self.go('delete','docs/c')
        self.go('delete','docs/c',confirm=True);self.assertFalse((self.root/'c').exists())
        with self.assertRaises(OSError):self.go('delete','docs/目录',confirm=True)
    def test_bounds(self):
        for kw in [dict(id='bad',size=0),dict(id=self.key,size=-1)]:
            with self.assertRaises(ValueError):self.go('begin','docs/q',**kw)
        with self.assertRaises(ValueError):self.go('exec')
    def test_clash(self):
        p='docs/empty';kw=dict(id=self.key,size=0);self.go('begin',p,**kw);f=self.root/'empty';f.write_bytes(b'original')
        with self.assertRaises(FileExistsError):self.go('finish',p,sha=hashlib.sha256().hexdigest(),**kw)
        self.assertEqual(f.read_bytes(),b'original')
    def test_retry_chunk(self):
        p='docs/a';kw=dict(id=self.key,size=3);self.go('begin',p,**kw)
        for _ in range(2):self.assertEqual(self.go('put',p,b'abc',offset=0,**kw)[0]['offset'],3)
        with self.assertRaises(ValueError):self.go('put',p,b'xyz',offset=0,**kw)
    def test_hardlink(self):
        f=self.root/'a';f.write_bytes(b'0');os.link(f,self.root/'b')
        self.assertEqual(self.go('list')[0]['items'],[])
        with self.assertRaises(PermissionError):self.go('delete','docs/a',confirm=True)
    def test_resume_read(self):
        f=self.root/'a';f.write_bytes(b'1122');st=self.go('list')[0]['items'][0]['stamp']
        self.assertEqual(self.go('digest','docs/a',stamp=st)[0]['sha'],hashlib.sha256(b'1122').hexdigest())
    def test_session_scope(self):
        import ast
        source=(Path(__file__).parent/'rtc_android_gateway.py').read_text('utf8')
        tree=ast.parse(source)
        method=next(n for n in ast.walk(tree) if isinstance(n,ast.AsyncFunctionDef) and n.name=='handle')
        self.assertIn('files-v1',source)
        self.assertTrue(any('file_sessions' in ast.unparse(node) for node in ast.walk(method)))
        branch=[n for n in ast.walk(method) if isinstance(n,ast.If) and 'files-v1' in ast.unparse(n.test)][0]
        self.assertNotIn('ensure_engine',ast.unparse(branch))
        self.assertNotIn('ensure_engine',source[source.index('def serve_file'):source.index('def serve_file')+2000] if 'def serve_file' in source else '')
    def test_wire(self):
        import asyncio, struct, rtc_mobile_files as files
        class Sess:
            def __init__(self):self.end=time.monotonic()+60;self.buf=b''
            def perform(self,q,body):self.buf=body;return {'value':len(body)},body
        class W:
            def __init__(self):self.out=b''
            def write(self,b):self.out+=b
            async def drain(self):pass
        async def go():
            r=asyncio.StreamReader();r.feed_data(struct.pack('!II',len(b'{"op":"echo"}'),3)+b'{"op":"echo"}'+b'abc');r.feed_eof()
            w=W();s=Sess();await files.serve(r,w,s)
            return s.buf,w.out
        buf,out=asyncio.run(go())
        self.assertEqual(buf,b'abc');self.assertTrue(out.endswith(b'{"value":3,"ok":true}abc'))
    def test_wire_error(self):
        import asyncio, struct, json, rtc_mobile_files as files
        class Sess:
            end=time.monotonic()+60
            def perform(self,q,body):raise PermissionError()
        class W:
            def __init__(self):self.out=b''
            def write(self,b):self.out+=b
            async def drain(self):pass
        async def go():
            r=asyncio.StreamReader();r.feed_data(struct.pack('!II',13,0)+b'{"op":"deny"}');r.feed_eof()
            w=W();await files.serve(r,w,Sess());return w.out
        out=asyncio.run(go())
        n=struct.unpack('!II',out[:8])[0];reply=json.loads(out[8:8+n])
        self.assertEqual(reply['error'],'denied')
    def test_copytree(self):
        d=self.root/'src';d.mkdir();(d/'a').write_bytes(b'ab');(d/'sub').mkdir();(d/'sub'/'b').write_bytes(b'cd')
        with self.assertRaises(FileExistsError):self.go('copy','docs/src',to='docs/src')
        self.go('copy','docs/src',to='docs/dst');self.assertEqual((self.root/'dst'/'sub'/'b').read_bytes(),b'cd')
        with self.assertRaises(FileExistsError):self.go('copy','docs/src',to='docs/dst')
