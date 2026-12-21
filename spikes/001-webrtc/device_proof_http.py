"""Loopback-only HTTPS proof transport for the WebRTC test harness."""
import json
from ipaddress import ip_address
from string import hexdigits

from aiohttp import web

from device_identity import challenge_matches


def decode_hex(value, limit):
    if (not isinstance(value, str) or not 2 <= len(value) <= 2 * limit
            or len(value) % 2 or any(c not in hexdigits for c in value)):
        raise ValueError('invalid hex field')
    return bytes.fromhex(value)


def proof_app(identity, accepted):
    @web.middleware
    async def guard(request, handler):
        transport = request.transport
        if transport is None or transport.get_extra_info('ssl_object') is None or 'Origin' in request.headers:
            raise web.HTTPForbidden()
        for name in ('sockname', 'peername'):
            addr = transport.get_extra_info(name)
            if not addr or not ip_address(addr[0]).is_loopback:
                raise web.HTTPForbidden()
        if (request.content_length or 0) >= 1024:
            raise web.HTTPRequestEntityTooLarge(max_size=1024, actual_size=request.content_length)
        if request.content_type != 'application/json':
            raise web.HTTPUnsupportedMediaType()
        return await handler(request)

    async def challenge(request):
        try:
            body = await request.json()
            public = decode_hex(body['public'], 128)
            ticket = identity.issue(public, body['scope'])
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest() from None
        if ticket is None:
            raise web.HTTPForbidden()
        return web.json_response({'challenge': ticket.hex()}, headers={'Cache-Control': 'no-store'})

    async def proof(request):
        try:
            body = await request.json()
            ticket = decode_hex(body['challenge'], 128)
            signature = decode_hex(body['signature'], 72)
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest() from None
        lease = identity.verify(ticket, signature)
        if lease is None:
            raise web.HTTPForbidden()
        if accepted.full():
            raise web.HTTPConflict()
        accepted.put_nowait(lease)
        return web.Response(status=204, headers={'Cache-Control': 'no-store'})

    app = web.Application(client_max_size=1024, middlewares=[guard])
    app.add_routes([web.post('/challenge', challenge), web.post('/proof', proof)])
    return app


async def prove(client, device, host_id, scope):
    public = device.public()
    async with client.post('/challenge', json={'public': public.hex(), 'scope': scope}, allow_redirects=False) as response:
        if response.status != 200:
            return False
        try:
            raw = bytearray()
            async for chunk in response.content.iter_chunked(1024):
                if len(raw) + len(chunk) > 1024:
                    return False
                raw.extend(chunk)
            ticket = decode_hex(json.loads(raw)['challenge'], 128)
        except (ValueError, KeyError, TypeError):
            return False
    if not challenge_matches(ticket, host_id, public, scope):
        return False
    body = {'challenge': ticket.hex(), 'signature': device.sign(ticket).hex()}
    async with client.post('/proof', json=body, allow_redirects=False) as response:
        return response.status == 204
