"""Loopback-only WebRTC signaling experiment. Not a deployment server."""
import argparse
import asyncio
import hmac
import json
import logging
import secrets
from contextlib import suppress
from pathlib import Path
from time import monotonic
from aiohttp import web, WSMsgType, WSCloseCode


def create_app(token, *, diagnostics=False, viewer_allowed=None, viewer_control=None, viewer_ticket=None,
               require_tls=False, input_hook=None, input_token=None):
    if viewer_allowed is not None and type(viewer_control) is not bool:
        raise ValueError('Scoped viewer authorization requires an explicit control policy')
    if viewer_ticket is not None and (viewer_allowed is None or not viewer_ticket or viewer_ticket == token):
        raise ValueError('Viewer ticket requires an independent credential and a scoped grant')
    ticket_until = monotonic() + 60
    ticket_used = False
    peers = {}
    @web.middleware
    async def tls_only(request, handler):
        transport = request.transport
        if transport is None or transport.get_extra_info('ssl_object') is None:
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(middlewares=[tls_only] if require_tls else [])
    viewer_revoked = False

    async def shutdown_peers(_app):
        await asyncio.gather(*(ws.close(code=WSCloseCode.GOING_AWAY, message=b'Server stopping')
                               for ws in tuple(peers.values()) if ws.prepared and not ws.closed),
                             return_exceptions=True)

    app.on_shutdown.append(shutdown_peers)

    async def revoke_viewer():
        nonlocal viewer_revoked
        viewer_revoked = True
        viewer = peers.get('viewer')
        if viewer and viewer.prepared and not viewer.closed:
            await viewer.close(code=WSCloseCode.POLICY_VIOLATION, message=b'Access revoked')

    async def check_viewer():
        if viewer_revoked:
            return False
        if viewer_allowed is None:
            return True
        try:
            return bool(await asyncio.to_thread(viewer_allowed)) and not viewer_revoked
        except Exception:
            record('viewer', 'authorization-check-failed')
            return False

    async def watch_viewer():
        while await check_viewer():
            await asyncio.sleep(0.1)
        await revoke_viewer()

    async def watch_context(_app):
        task = asyncio.create_task(watch_viewer())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    if viewer_allowed is not None:
        app.cleanup_ctx.append(watch_context)

    def record(role, outcome):
        if diagnostics:
            logging.getLogger(__name__).info('signal role=%s outcome=%s', role, outcome)

    async def index(request):
        return web.FileResponse(Path(__file__).with_name('index.html'), headers={
            'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store',
        })

    async def signal(request):
        nonlocal ticket_used
        role = request.query.get('role')
        if role not in ('host', 'viewer'):
            role = 'invalid'
        provided = request.query.get('token', '')
        expected_token = viewer_ticket if role == 'viewer' and viewer_ticket is not None else token
        if not hmac.compare_digest(provided.encode(), expected_token.encode()):
            record(role, 'rejected-token')
            raise web.HTTPForbidden()
        origin = f'{request.scheme}://{request.host}'
        if request.headers.get('Origin', None if require_tls else origin) != origin:
            record(role, 'rejected-origin')
            raise web.HTTPForbidden()
        if role == 'invalid':
            record(role, 'rejected-role')
            raise web.HTTPBadRequest()
        if role == 'viewer' and not await check_viewer():
            record(role, 'rejected-revoked')
            raise web.HTTPForbidden()
        single_use = role == 'viewer' and viewer_ticket is not None
        if single_use and (ticket_used or monotonic() >= ticket_until):
            record(role, 'rejected-ticket')
            raise web.HTTPForbidden()
        if role in peers:
            record(role, 'rejected-duplicate')
            raise web.HTTPConflict()
        other = 'host' if role == 'viewer' else 'viewer'
        ws = web.WebSocketResponse(max_msg_size=64 * 1024, heartbeat=20, timeout=2)
        if not ws.can_prepare(request).ok:
            record(role, 'rejected-upgrade')
            raise web.HTTPBadRequest()
        if single_use:
            ticket_used = True
        peers[role] = ws
        try:
            await ws.prepare(request)
            if role == 'viewer' and not await check_viewer():
                await ws.close(code=WSCloseCode.POLICY_VIOLATION)
                return ws
            record(role, 'accepted')
            peer = peers.get(other)
            if peer and peer.prepared and not peer.closed:
                ready = {'type': 'ready'}
                if viewer_control is not None:
                    ready['control'] = viewer_control
                await ws.send_json(ready)
                await peer.send_json(ready)
            else:
                await ws.send_json({'type': 'waiting'})
            async for msg in ws:
                if viewer_revoked:
                    continue
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                expected = 'offer' if role == 'host' else 'answer'
                if not isinstance(data, dict) or data.get('type') != expected or not isinstance(data.get('sdp'), str):
                    continue
                if 'retry' in data and data['retry'] is not True:
                    continue
                peer = peers.get(other)
                if peer and peer.prepared and not peer.closed:
                    payload = {'type': expected, 'sdp': data['sdp']}
                    if data.get('retry') is True:
                        payload['retry'] = True
                    await peer.send_json(payload)
        except ConnectionError:
            pass
        finally:
            record(role, 'closed')
            peers.pop(role, None)
            peer = peers.get(other)
            if peer and peer.prepared and not peer.closed:
                try:
                    await peer.send_json({'type': 'peer-left'})
                except ConnectionError:
                    pass
        return ws

    app.router.add_get('/', index)
    async def clipboard_script(_):
        return web.FileResponse(Path(__file__).with_name('clipboard_fixture.js'), headers={'Cache-Control': 'no-store'})
    app.router.add_get('/clipboard_fixture.js', clipboard_script)

    async def file_script(_request):
        return web.FileResponse(Path(__file__).with_name('file_fixture.js'), headers={'Cache-Control': 'no-store'})

    app.router.add_get('/file_fixture.js', file_script)
    app.router.add_get('/signal', signal)

    async def fixture_input(request):
        if not input_hook or not input_token:
            raise web.HTTPNotFound()
        if request.headers.get('X-Hermes-Fixture') != input_token:
            raise web.HTTPForbidden()
        try:
            result = await asyncio.to_thread(input_hook, 'run')
        except Exception as error:
            result = {'error': f'{type(error).__name__}: {error}'}
        return web.json_response(result, headers={'Cache-Control': 'no-store'})

    app.router.add_post('/fixture-input', fixture_input)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18765)
    args = parser.parse_args()
    token = secrets.token_urlsafe(24)
    for role in ('host', 'viewer'):
        print(f'{role}: http://127.0.0.1:{args.port}/#{role}:{token}', flush=True)
    web.run_app(create_app(token), host='127.0.0.1', port=args.port, access_log=None)


if __name__ == '__main__':
    main()
