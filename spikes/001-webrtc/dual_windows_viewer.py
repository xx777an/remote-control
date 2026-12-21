"""Temporary two-machine identity/signaling fixture; no media or OS input."""
import asyncio
import json
import socket
import sys
from pathlib import Path
from uuid import UUID

from aiohttp import WSServerHandshakeError, WSMsgType
from yarl import URL
from device_proof_tls import open_proof_client


async def receive_fixture(url, ca, token, ready):
    async with open_proof_client(url, ca) as client:
        try:
            ws = await client.ws_connect('/signal', params={'role':'viewer', 'token':token}, origin=str(url.origin()))
        except WSServerHandshakeError as error:
            if error.status == 403:
                return 'DENIED'
            raise
        async with ws:
            if await ws.receive_json(timeout=6) != {'type':'ready', 'control':False}:
                raise RuntimeError('viewer did not receive view-only grant')
            if await ws.receive_json(timeout=6) != {'type':'offer', 'sdp':'fixture-only-offer'}:
                raise RuntimeError('unexpected fixture signal')
            await ws.send_json({'type':'answer', 'sdp':'fixture-only-answer'})
            ready()
            msg = await ws.receive(timeout=8)
            if msg.type == WSMsgType.CLOSE and msg.data == 1008:
                return 'REVOKED'
            raise RuntimeError('viewer did not observe policy close')


async def main():
    if socket.gethostname().lower() != '147kf-59':
        raise RuntimeError('wrong viewer host')
    request = json.loads(sys.stdin.buffer.readline(8192))
    action = request['action']
    if action in ('key', 'proof'):
        from windows_identity import WindowsIdentity
        path = Path(__file__).with_name('viewer.sqlite')
        if action == 'proof' and not path.is_file():
            raise RuntimeError('missing device identity')
        device = WindowsIdentity(path)
        if action == 'key':
            return device.public().hex()
    url = URL(request['url'])
    if url.host != '127.0.0.1':
        raise RuntimeError('expected local end of the private test tunnel')
    if action == 'proof':
        from device_proof_http import prove
        async with open_proof_client(url, request['ca']) as client:
            ok = await prove(client, device, UUID(request['host_id']), request['scope'])
        return 'PROVED' if ok else 'DENIED'
    if action == 'signal':
        return await receive_fixture(url, request['ca'], request['token'], lambda: print('VIEW_ONLY_READY', flush=True))
    raise RuntimeError('unknown fixture action')


if __name__ == '__main__':
    print(asyncio.run(main()), flush=True)
