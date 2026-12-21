"""147 side: byte-exact download and upload over the pinned mTLS fixture."""
import asyncio
import hashlib
import json
from pathlib import Path
import ssl
import socket
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

from aiohttp import ClientSession, ClientTimeout, TCPConnector
from yarl import URL
from direct_admission import request_admission
from windows_identity import WindowsIdentity


async def run(req):
    assert socket.gethostname().lower() == '147kf-59'
    root = Path(__file__).resolve().parent
    device = WindowsIdentity(root / 'viewer.sqlite')
    url = URL(req['url'])
    host = UUID(req['host'])
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_verify_locations(cadata=req['ca'])
    with TemporaryDirectory(prefix='client-tls-', dir=root) as work:
        cert, key = Path(work) / 'cert.pem', Path(work) / 'key.pem'
        cert.write_text(req['cert'], encoding='ascii')
        key.write_text(req['key'], encoding='ascii')
        tls.load_cert_chain(cert, key)
    work_dir = root / 'received'
    work_dir.mkdir(exist_ok=True)
    async with ClientSession(base_url=url, connector=TCPConnector(ssl=tls, local_addr=('192.168.6.3', 0)),
                             trust_env=False, timeout=ClientTimeout(total=60)) as client:
        if req['action'] == 'download':
            ticket = await request_admission(client, device, host)
            assert ticket, 'admission denied'
            target = work_dir / req['name']
            digest, seen = hashlib.sha256(), 0
            marks = []
            async with client.get('/file', headers={'Authorization': 'Bearer ' + ticket}) as response:
                assert response.status == 200 and int(response.headers['Content-Length']) == req['size']
                with open(target, 'wb') as handle:
                    async for chunk in response.content.iter_chunked(1 << 16):
                        seen += len(chunk)
                        digest.update(chunk)
                        handle.write(chunk)
                        marks.append(round(seen / req['size'], 3))
            assert seen == req['size'] and digest.hexdigest() == req['sha256']
            print(json.dumps({'downloaded': req['name'], 'bytes': seen,
                              'first_progress': marks[0] if marks else None,
                              'last_progress': marks[-2] if len(marks) > 1 else None}), flush=True)
        elif req['action'] in ('upload', 'upload_conflict'):
            source = work_dir / req['name']
            source.write_bytes(bytes(range(256)) * 4096)
            size, digest = source.stat().st_size, hashlib.sha256(source.read_bytes()).hexdigest()
            ticket = await request_admission(client, device, host)
            assert ticket, 'admission denied'
            headers = {'Authorization': 'Bearer ' + ticket, 'X-File-Name': req['name'],
                       'X-File-Sha256': digest, 'X-File-Size': str(size)}
            with source.open('rb') as handle:
                async with client.put('/file', data=handle, headers=headers) as response:
                    if req['action'] == 'upload_conflict':
                        assert response.status == 409, response.status
                        print(json.dumps({'conflict': req['name'], 'status': 409}), flush=True)
                        return
                    assert response.status == 200, response.status
                    body = await response.json()
            assert body == {'stored': req['name'], 'bytes': size}
            print(json.dumps({'uploaded': req['name'], 'bytes': size, 'sha256': digest}), flush=True)
        else:
            raise ValueError('unknown action')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    asyncio.run(run(json.loads(sys.stdin.buffer.readline(12000))))
