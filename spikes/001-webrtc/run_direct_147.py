"""One-shot authorized direct LAN WSS smoke test; no forwarding, screens or input."""
import asyncio
import base64
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4

from aiohttp import web, WSMsgType
from run_dual_windows import SCP_ROOT, command, pyexec
from scoped_tls import scoped_listener

HOST, VIEWER = '192.168.6.2', '192.168.6.3'
PAYLOAD = 'direct-lan-fixture-v1'
RECEIPT = 'direct-lan-received-v1'

# The SSH command carries source code only. The disposable credentials travel on stdin.
CLIENT = r'''
import asyncio, json, pathlib, shutil, socket, ssl, sys
import aiohttp

async def run():
    assert socket.gethostname().lower() == '147kf-59'
    cfg = json.loads(sys.stdin.buffer.read(12000))
    scratch = pathlib.Path(cfg['scratch'])
    url = 'wss://192.168.6.2:' + str(cfg['port']) + '/fixture'
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_verify_locations(cadata=cfg['ca'])
    scratch.mkdir()
    try:
        (scratch / 'cert.pem').write_text(cfg['cert'], encoding='ascii')
        (scratch / 'key.pem').write_text(cfg['key'], encoding='ascii')
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=tls, local_addr=('192.168.6.3', 0)),
                                         trust_env=False, timeout=aiohttp.ClientTimeout(total=4)) as session:
            try:
                async with session.ws_connect(url):
                    raise AssertionError('client without certificate was admitted')
            except (aiohttp.ClientConnectionError, TimeoutError) as error:
                if isinstance(error, TimeoutError):
                    raise AssertionError('negative control timed out') from None
        tls.load_cert_chain(scratch / 'cert.pem', scratch / 'key.pem')
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=tls, local_addr=('192.168.6.3', 0)),
                                         trust_env=False, timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.ws_connect(url) as ws:
                await ws.send_str('direct-lan-fixture-v1')
                receipt = await ws.receive(timeout=3)
                assert receipt.type == aiohttp.WSMsgType.TEXT and receipt.data == 'direct-lan-received-v1'
    finally:
        shutil.rmtree(scratch)
    assert not scratch.exists()
    print('147_DIRECT_WSS_PASS NO_CERT_REJECTED REMOTE_KEYS_REMOVED', flush=True)

asyncio.run(run())
'''


async def run(root):
    remote_dir = f'{SCP_ROOT}/rc-direct-{uuid4().hex}'
    marker = []
    port = None
    app = web.Application()

    async def fixture(request):
        ws = web.WebSocketResponse(max_msg_size=128)
        await ws.prepare(request)
        msg = await ws.receive(timeout=3)
        if msg.type != WSMsgType.TEXT or msg.data != PAYLOAD or marker:
            await ws.close(code=1008)
            return ws
        marker.append(request.transport.get_extra_info('peername')[0])
        await ws.send_str(RECEIPT)
        await ws.close()
        return ws

    app.router.add_get('/fixture', fixture)
    source = base64.b64encode(CLIENT.encode('ascii')).decode('ascii')
    try:
        async with scoped_listener(app, root, HOST, VIEWER, seconds=30, allow_lan=True) as (url, _, _):
            port = url.port
            creds = root / 'client-tls'
            # The same CA is used by the server and provided to the client via the explicit trust context.
            ca_file = root / 'server-tls' / 'ca.pem'
            request = {'port': port, 'scratch': remote_dir, 'ca': ca_file.read_text('ascii'),
                       'cert': (creds / 'cert.pem').read_text('ascii'), 'key': (creds / 'key.pem').read_text('ascii')}
            result = await command(pyexec(f"exec(__import__('base64').b64decode('{source}'))"),
                                   json.dumps(request).encode('ascii'), step='147 direct WSS')
            assert result == '147_DIRECT_WSS_PASS NO_CERT_REJECTED REMOTE_KEYS_REMOVED'
            assert marker == [VIEWER]
            print(result, flush=True)
    finally:
        if port is not None:
            assert not (root / 'client-tls' / 'key.pem').exists()
            assert not (root / 'server-tls' / 'leaf-key.pem').exists()
            clean = await command(pyexec("import pathlib,shutil,socket; assert socket.gethostname().lower()=='147kf-59'; "
                f"p=pathlib.Path('{remote_dir}'); shutil.rmtree(p) if p.is_dir() else None; assert not p.exists(); "
                f"s=socket.socket(); s.settimeout(2); assert s.connect_ex(('{HOST}',{port})) != 0; print('CLEAN')"),
                step='147 direct cleanup')
            assert clean == 'CLEAN'
            with socket.socket() as s:
                s.settimeout(1)
                assert s.connect_ex((HOST, port)) != 0
            print('DIRECT_CLEAN PORT_CLOSED KEYS_REMOVED_BOTH_HOSTS', flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-direct-147'] or not __debug__:
        raise SystemExit('requires xj-f and explicit --authorized-direct-147')
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='rc-direct-', dir=scratch) as work:
        asyncio.run(asyncio.wait_for(run(Path(work)), timeout=55))
    print('DIRECT_147_PASS', flush=True)
