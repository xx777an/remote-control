"""View-only synthetic admission fixture. Serve only behind scoped_tls.scoped_listener."""
import asyncio
import hashlib
import json
import re
import secrets
from pathlib import Path
from time import monotonic

from aiohttp import web, WSMsgType

from device_identity import challenge_matches
from device_proof_http import decode_hex

_TOKEN = re.compile(r'[A-Za-z0-9_-]{32}', re.ASCII)
_NO_STORE = {'Cache-Control': 'no-store'}


_NAME = re.compile(r'[^/\\\x00-\x1f<>:"|?*]{1,180}', re.ASCII)
_HEX64 = re.compile(r'[0-9a-f]{64}', re.ASCII)
MAX_FILE = 64 * 1024 * 1024


def admission_app(identities, grants, files=None):
    tickets = {}
    active = False

    @web.middleware
    async def native_tls_only(request, handler):
        channel = request.transport.get_extra_info('ssl_object') if request.transport else None
        if channel is None or not channel.getpeercert(binary_form=True) or 'Origin' in request.headers:
            raise web.HTTPForbidden()
        if request.method == 'POST' and request.content_type != 'application/json':
            raise web.HTTPUnsupportedMediaType()
        return await handler(request)

    def prune(now):
        for token, (_, expiry) in list(tickets.items()):
            if expiry <= now:
                del tickets[token]

    async def challenge(request):
        try:
            body = await request.json()
            public = decode_hex(body['public'], 128)
            scope = body['scope']
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest() from None
        if scope != 'view':
            raise web.HTTPForbidden()
        try:
            pending = identities.issue(public, scope)
        except (ValueError, TypeError):
            raise web.HTTPBadRequest() from None
        if pending is None:
            raise web.HTTPForbidden()
        return web.json_response({'challenge': pending.hex()}, headers=_NO_STORE)

    async def proof(request):
        try:
            body = await request.json()
            pending = decode_hex(body['challenge'], 128)
            signature = decode_hex(body['signature'], 72)
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest() from None
        lease = identities.verify(pending, signature)
        if lease is None or lease.scope != 'view':
            raise web.HTTPForbidden()
        now = monotonic()
        prune(now)
        if len(tickets) >= 8:
            raise web.HTTPTooManyRequests()
        token = secrets.token_urlsafe(24)
        tickets[token] = lease, now + 10
        return web.json_response({'ticket': token}, headers=_NO_STORE)

    async def fixture(request):
        nonlocal active
        token = request.headers.get('Authorization', '').removeprefix('Bearer ')
        if not request.headers.get('Authorization', '').startswith('Bearer ') or not _TOKEN.fullmatch(token):
            raise web.HTTPForbidden()
        prune(monotonic())
        record = tickets.get(token)
        if record is None or not grants.current(record[0]):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=128)
        if not ws.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        if active:
            raise web.HTTPConflict()
        del tickets[token]
        active = True
        lease = record[0]
        try:
            await ws.prepare(request)
            if grants.current(lease):
                await ws.send_str('view-only')
            while grants.current(lease):
                try:
                    msg = await ws.receive(timeout=0.1)
                except TimeoutError:
                    continue
                if msg.type != WSMsgType.TEXT:
                    break
                if msg.data != 'fixture:hello' or not grants.current(lease):
                    await ws.close(code=1008)
                    return ws
                await ws.send_str('fixture:ack')
            await ws.close(code=1000 if grants.current(lease) else 1008)
            return ws
        finally:
            active = False

    def consume(request):
        header = request.headers.get('Authorization', '')
        token = header.removeprefix('Bearer ')
        if not header.startswith('Bearer ') or not _TOKEN.fullmatch(token):
            raise web.HTTPForbidden()
        prune(monotonic())
        record = tickets.pop(token, None)
        if record is None or not grants.current(record[0]):
            raise web.HTTPForbidden()
        return record[0]

    async def download(request):
        consume(request)
        source = Path(files['download'])
        if not source.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(source, headers={'Cache-Control': 'no-store'})

    async def upload(request):
        consume(request)
        name = request.headers.get('X-File-Name', '')
        digest = request.headers.get('X-File-Sha256', '')
        size = request.headers.get('X-File-Size', '')
        if (not _NAME.fullmatch(name) or name in ('.', '..') or not _HEX64.fullmatch(digest)
                or not size.isdigit() or not 0 <= int(size) <= MAX_FILE):
            raise web.HTTPBadRequest()
        target = Path(files['upload_dir'])
        target.mkdir(parents=True, exist_ok=True)
        destination = target / name
        if destination.exists():
            raise web.HTTPConflict()
        part = target / f'.{digest[:16]}.part'
        hasher = hashlib.sha256()
        received = 0
        try:
            with open(part, 'wb') as handle:
                async for chunk in request.content.iter_chunked(1 << 16):
                    received += len(chunk)
                    if received > int(size):
                        raise web.HTTPRequestEntityTooLarge(max_size=int(size), actual_size=received)
                    hasher.update(chunk)
                    handle.write(chunk)
            if received != int(size) or hasher.hexdigest() != digest:
                raise web.HTTPBadRequest()
            part.replace(destination)
        finally:
            part.unlink(missing_ok=True)
        return web.json_response({'stored': name, 'bytes': received}, headers=_NO_STORE)

    app = web.Application(client_max_size=MAX_FILE + 1024 if files is not None else 1024,
                          middlewares=[native_tls_only])
    app.add_routes([web.post('/challenge', challenge), web.post('/proof', proof), web.get('/fixture', fixture)])
    if files is not None:
        app.add_routes([web.get('/file', download), web.put('/file', upload)])
    return app


async def read_reply(response):
    body = bytearray()
    async for chunk in response.content.iter_chunked(1024):
        if len(body) + len(chunk) > 1024:
            raise ValueError('oversized fixture reply')
        body.extend(chunk)
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError('expected fixture reply object')
    return data


async def request_admission(client, device, host, scope='view'):
    public = device.public()
    async with client.post('/challenge', json={'public': public.hex(), 'scope': scope}, allow_redirects=False) as response:
        if response.status != 200:
            return None
        try:
            pending = decode_hex((await read_reply(response))['challenge'], 128)
        except (ValueError, KeyError, TypeError):
            return None
    if not challenge_matches(pending, host, public, scope):
        return None
    data = {'challenge': pending.hex(), 'signature': device.sign(pending).hex()}
    async with client.post('/proof', json=data, allow_redirects=False) as response:
        if response.status != 200:
            return None
        try:
            token = (await read_reply(response)).get('ticket')
        except ValueError:
            return None
        return token if isinstance(token, str) and _TOKEN.fullmatch(token) else None