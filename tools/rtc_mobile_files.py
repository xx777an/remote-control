"""Scoped mobile files. Never perform filesystem work as the gateway service."""
import asyncio, ctypes, hashlib, json, os, re, shutil, struct, time, threading
from pathlib import Path
from contextlib import contextmanager, suppress

BLOCK=512*1024

def valid(s):
    return (isinstance(s,str) and 0<len(s)<=255 and not s.startswith('.') and
            not s.lower().startswith('~rtc-') and s[-1] not in ' .' and
            not re.search(r'[\x00-\x1f:/\\*?"<>|]',s) and not os.path.isreserved(s))

def clean(p):
    if not p.is_absolute() or not re.fullmatch('[A-Za-z]:',p.drive):raise PermissionError()
    for part in [*reversed(p.parents),p]:
        try:st=part.lstat()
        except FileNotFoundError:
            if part==p:break
            raise
        if st.st_file_attributes & 0x400:raise PermissionError()
        if part==p and not part.is_dir() and st.st_nlink!=1:raise PermissionError()
    if p.resolve()!=p:raise PermissionError()
    return p

def stamp(st):return '%x-%x-%x'%(st.st_ino,st.st_mtime_ns,st.st_size)

def number(x):
    if type(x)!=int or not 0<=x<=1<<44:raise ValueError()
    return x

class Store:
    def __init__(self,roots):self.roots={k:v.resolve(strict=True) for k,v in roots.items()}
    def path(self,s,root=False):
        if not isinstance(s,str) or len(s)>4096:raise ValueError()
        k,*parts=s.split('/')
        if k not in self.roots or not root and not parts or not all(map(valid,parts)):raise PermissionError()
        p=self.roots[k].joinpath(*parts)
        return clean(p)
    def copytree(self,src,dst,count):
        if dst.exists():raise FileExistsError()
        if src.is_dir():
            dst.mkdir()
            with os.scandir(src) as it:
                for e in it:
                    if not valid(e.name):continue
                    st=e.stat(follow_symlinks=False)
                    if st.st_file_attributes&(0x400|0x200) or (not e.is_dir(follow_symlinks=False) and st.st_nlink>1):continue
                    count=self.copytree(Path(e.path),dst/e.name,count+1)
                    if count>10000:raise ValueError('limit')
        else:
            with src.open('rb') as f,dst.open('xb') as o:shutil.copyfileobj(f,o,BLOCK)
        return count
    def call(self,q,body=b''):
        op=q.get('op');s=q.get('path','')
        if op=='list':
            if not s:return {'items':[dict(name=k,dir=True,size=0) for k in self.roots]},b''
            directory=self.path(s,True);items=[]
            with os.scandir(directory) as it:
                for f in it:
                    if not valid(f.name):continue
                    try:
                        st=os.stat(f.path,follow_symlinks=False);folder=f.is_dir(follow_symlinks=False)
                        if st.st_file_attributes & (0x400|0x200) or not folder and st.st_nlink>1:continue
                        items.append(dict(name=f.name,dir=folder,size=0 if folder else st.st_size,stamp=stamp(st)))
                    except OSError:continue
                    if len(items)>10000:raise ValueError('limit')
            items.sort(key=lambda x:(not x['dir'],x['name'].casefold()))
            offset=number(q.get('offset',0));return dict(items=items[offset:offset+256],more=len(items)>offset+256),b''
        if op not in ('get','mkdir','delete','copy','move','begin','put','finish','abort','digest'):raise ValueError()
        p=self.path(s)
        if op=='digest':
            with p.open('rb') as f:
                st=os.fstat(f.fileno())
                if stamp(st)!=q['stamp']:raise ValueError('changed')
                sha=hashlib.file_digest(f,'sha256').hexdigest()
                if stamp(os.fstat(f.fileno()))!=q['stamp']:raise ValueError('changed')
                return dict(sha=sha),b''
        if op=='get':
            off=number(q['offset'])
            with p.open('rb') as f:
                st=os.fstat(f.fileno())
                if stamp(st)!=q['stamp'] or off>st.st_size:raise ValueError('changed')
                f.seek(off);data=f.read(BLOCK)
                if stamp(os.fstat(f.fileno()))!=q['stamp']:raise ValueError('changed')
                return dict(offset=off),data
        if op=='mkdir':p.mkdir();return {},b''
        if op in ('delete','move','copy'):
            if 'stamp' in q and stamp(p.stat())!=q['stamp']:raise ValueError('changed')
            if op=='delete':
                if q.get('confirm') is not True:raise PermissionError()
                if p.is_dir():p.rmdir()
                else:p.unlink()
            else:
                dst=self.path(q['to'])
                if dst.exists():raise FileExistsError()
                if dst.is_relative_to(p):raise ValueError()
                if op=='move':
                    if dst.exists():raise FileExistsError()
                    p.rename(dst)
                else:
                    self.copytree(p,dst,0)

            return {},b''
        uid=q['id'];size=number(q['size'])
        if not isinstance(uid,str) or not re.fullmatch('[a-f0-9]{32}',uid):raise ValueError()
        suffix=hashlib.sha256((uid+'|'+s+'|'+str(size)).encode()).hexdigest()
        part=clean(p.with_name('~rtc-'+suffix+'.part'))
        if op=='abort':part.unlink(missing_ok=True);return {},b''
        if p.exists():raise FileExistsError()
        if op=='begin':
            if not part.exists():part.open('xb').close()
            n=part.stat().st_size
            if n>size:raise ValueError()
            return dict(offset=n),b''
        if op=='put':
            off=number(q['offset'])
            if not 0<len(body)<=BLOCK or off+len(body)>size:raise ValueError()
            with part.open('r+b') as f:
                end=f.seek(0,2)
                if off>end:raise ValueError('changed')
                f.seek(off);have=f.read(len(body));f.seek(off)
                if off+len(body)>end:
                    if off!=end:raise ValueError('changed')
                    f.write(body)
                elif have!=body:raise ValueError('changed')
                f.flush()
            return dict(offset=off+len(body)),b''
        with part.open('rb') as f:
            if os.fstat(f.fileno()).st_size!=size or hashlib.file_digest(f,'sha256').hexdigest()!=q['sha']:raise ValueError('changed')
        if p.exists():raise FileExistsError()
        k32=ctypes.WinDLL('kernel32',use_last_error=True)
        k32.MoveFileExW.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_uint];k32.MoveFileExW.restype=ctypes.c_int
        if not k32.MoveFileExW(str(part),str(p),0):
            err=ctypes.get_last_error()
            if err in (80,183):raise FileExistsError()
            raise OSError(err)
        return {},b''

@contextmanager
def console():
    import win32security as security
    k=ctypes.windll.kernel32;t=ctypes.c_void_p()
    if not ctypes.windll.wtsapi32.WTSQueryUserToken(k.WTSGetActiveConsoleSessionId(),ctypes.byref(t)):
        raise PermissionError('console')
    try:
        profile=ctypes.create_unicode_buffer(32768);n=ctypes.c_ulong(len(profile))
        if not ctypes.windll.userenv.GetUserProfileDirectoryW(t,profile,ctypes.byref(n)):raise PermissionError('console')
        if not ctypes.windll.advapi32.ImpersonateLoggedOnUser(t):raise PermissionError('console')
        try:
            sid=security.ConvertSidToStringSid(security.GetTokenInformation(security.OpenThreadToken(-2,8,True),security.TokenUser)[0])
            if sid in ('S-1-5-18','S-1-5-19','S-1-5-20'):raise PermissionError('console')
            yield sid,Path(profile.value)
        finally:security.RevertToSelf()
    finally:k.CloseHandle(t)

def shares(profile):
    out={}
    for name in ('Downloads','Documents','Desktop','Pictures','Music','Videos'):
        p=profile/name
        try:
            if clean(p).is_dir():out[p.drive[0]+' · '+name]=p
        except OSError:pass
    for d in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        base=Path(d+':/')
        if ctypes.windll.kernel32.GetDriveTypeW(str(base))!=3:continue
        for folder in ('共享文件','远控文件'):
            try:
                if clean(base/folder).is_dir():out[d+' · '+folder]=base/folder
            except OSError:pass
    return out

class FileSession:
    def __init__(self):
        self.end=time.monotonic()+3600;self.lock=threading.Lock()
        with console() as (sid,profile):self.sid=sid;self.store=Store(shares(profile))
    def perform(self,q,body):
        with self.lock,console() as (sid,_):
            if self.sid!=sid or time.monotonic()>=self.end:raise PermissionError('console')
            self.end=min(self.end,time.monotonic()+3600)
            return self.store.call(q,body)

async def serve(reader,writer,session):
    while time.monotonic()<session.end:
        try:
            header=await asyncio.wait_for(reader.readexactly(8),180)
            n,m=struct.unpack('!II',header)
            if not 1<=n<=32768 or m>BLOCK:return
            raw=await asyncio.wait_for(reader.readexactly(n),20)
            body=await asyncio.wait_for(reader.readexactly(m),30)
            q=json.loads(raw)
            if not isinstance(q,dict):return
            try:
                response,payload=await asyncio.to_thread(session.perform,q,body)
                response['ok']=True
            except (OSError,ValueError,KeyError,TypeError) as exc:
                code=('exists' if isinstance(exc,FileExistsError) else 'denied' if isinstance(exc,PermissionError)
                      else 'missing' if isinstance(exc,FileNotFoundError) else 'changed' if str(exc)=='changed'
                      else 'limit' if str(exc)=='limit' else 'nonempty' if getattr(exc,'winerror',0)==145 else 'invalid')
                response,payload={'ok':False,'error':code},b''
            meta=json.dumps(response,ensure_ascii=False,separators=(',',':')).encode()
            writer.write(struct.pack('!II',len(meta),len(payload))+meta+payload)
            await asyncio.wait_for(writer.drain(),30)
        except (ValueError,RecursionError,asyncio.IncompleteReadError,TimeoutError,OSError):return
