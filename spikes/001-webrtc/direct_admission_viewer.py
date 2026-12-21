"""147's view-only test process: device proof and one fixed receipt, no desktop access."""
import asyncio
import json
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

from aiohttp import ClientSession, ClientTimeout, TCPConnector, WSServerHandshakeError, WSMsgType
from yarl import URL
from direct_admission import request_admission
from windows_identity import WindowsIdentity


async def run(req):
    root = Path(__file__).resolve().parent
    store = root / 'viewer.sqlite'
    action = req['action']
    if action != 'key' and not store.is_file():
        raise RuntimeError('existing device identity required')
    device = WindowsIdentity(store)
    if action == 'key':
        print(device.public().hex(), flush=True)
        return
    url = URL(req['url'])
    assert url.scheme == 'https' and url.host == '192.168.6.2' and url.path == '/'
    host = UUID(req['host'])
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_verify_locations(cadata=req['ca'])
    with TemporaryDirectory(prefix='client-tls-', dir=root) as work:
        cert, key = Path(work) / 'cert.pem', Path(work) / 'key.pem'
        cert.write_text(req['cert'], encoding='ascii')
        key.write_text(req['key'], encoding='ascii')
        tls.load_cert_chain(cert, key)
    async with ClientSession(base_url=url, connector=TCPConnector(ssl=tls, local_addr=('192.168.6.3', 0)),
                             trust_env=False, timeout=ClientTimeout(total=4)) as client:
        async def proof(scope='view'):
            return await request_admission(client, device, host, scope)

        async def ws_connect(ticket):
            return await client.ws_connect('/fixture', headers={'Authorization': 'Bearer ' + ticket})

        async def denied(ticket):
            try:
                async with await ws_connect(ticket):
                    raise AssertionError('old admission unexpectedly worked')
            except WSServerHandshakeError as error:
                assert error.status == 403

        async def verify(ws):
            assert await ws.receive_str(timeout=3) == 'view-only'
            await ws.send_str('fixture:hello')
            assert await ws.receive_str(timeout=3) == 'fixture:ack'

        if action == 'unapproved':
            assert await proof() is None
            print('UNAPPROVED_DENIED', flush=True)
        elif action == 'first':
            assert await proof('control') is None
            allowed = await proof()
            assert allowed
            async with await ws_connect(allowed) as ws:
                await verify(ws)
            await denied(allowed)
            print('FIRST_VIEW_OK CONTROL_DENIED REPLAY_DENIED', flush=True)
        elif action == 'reconnect':
            allowed = await proof()
            assert allowed
            async with await ws_connect(allowed) as ws:
                await verify(ws)
                unused = await proof()
                assert unused and unused != allowed
                print('RECONNECT_READY', flush=True)
                closed = await ws.receive(timeout=6)
                assert (closed.type, closed.data) == (WSMsgType.CLOSE, 1008)
            assert await proof() is None
            print('REVOKED FRESH_PROOF_DENIED', flush=True)
            instruction = await asyncio.to_thread(sys.stdin.buffer.readline, 64)
            if instruction.strip() == b'FINISH':
                print('OPERATOR_TRIAL_REVOKED', flush=True)
                return
            assert instruction.strip() == b'REGRANTED'
            await denied(unused)
            new = await proof()
            assert new and new != unused
            async with await ws_connect(new) as ws:
                await verify(ws)
            print('OLD_UNUSED_DENIED NEW_PROOF_OK', flush=True)
        else:
            raise ValueError('unknown test phase')


if __name__ == '__main__':
    if socket.gethostname().lower() != '147kf-59' or not __debug__:
        raise SystemExit('147 fixture only')
    asyncio.run(run(json.loads(sys.stdin.buffer.readline(12000))))
