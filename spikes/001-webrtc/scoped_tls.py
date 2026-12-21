"""Short-lived mTLS listener for the Windows-to-Windows fixture, not a deployment server."""
import asyncio
from contextlib import asynccontextmanager, suppress
import hashlib
import hmac
from pathlib import Path
import ssl

from aiohttp import web
from yarl import URL

from device_proof_tls import fixture_tls

_FIXTURE_PEERS = {('127.0.0.1', '127.0.0.2'), ('192.168.6.2', '192.168.6.3')}


def scoped_client(ca, folder=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=ca)
    if folder is not None:
        ctx.load_cert_chain(Path(folder) / 'cert.pem', Path(folder) / 'key.pem')
    return ctx


@asynccontextmanager
async def scoped_listener(app, folder, bind_ip, peer_ip, *, seconds=45, allow_lan=False):
    if (bind_ip, peer_ip) not in _FIXTURE_PEERS or type(seconds) is not int or not 1 <= seconds <= 45:
        raise ValueError('expected a fixed fixture address pair and bounded lifetime')
    if bind_ip != '127.0.0.1' and allow_lan is not True:
        raise ValueError('physical LAN fixture requires explicit opt-in')
    client_folder = folder / 'client-tls'
    tls, ca = fixture_tls(folder / 'server-tls', address=bind_ip, client_folder=client_folder)
    client_cert = scoped_client(ca, client_folder)
    expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert((client_folder / 'cert.pem').read_text('ascii'))).digest()
    loop = asyncio.get_running_loop()
    expires = None

    @web.middleware
    async def exact_peer(request, handler):
        transport = request.transport
        if transport is None or expires is None or loop.time() >= expires:
            raise web.HTTPForbidden()
        source = transport.get_extra_info('peername')
        channel = transport.get_extra_info('ssl_object')
        cert = channel.getpeercert(binary_form=True) if channel else None
        if not source or source[0] != peer_ip or not cert or not hmac.compare_digest(hashlib.sha256(cert).digest(), expected):
            raise web.HTTPForbidden()
        return await handler(request)

    app.middlewares.insert(0, exact_peer)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.5)
    task = None
    try:
        await runner.setup()
        site = web.TCPSite(runner, bind_ip, 0, ssl_context=tls)
        await site.start()
        address, port = runner.addresses[0][:2]
        if address != bind_ip:
            raise RuntimeError('unexpected listener address')
        expires = loop.time() + seconds

        async def expire():
            await asyncio.sleep(max(0, expires - loop.time()))
            await runner.cleanup()

        task = asyncio.create_task(expire())
        yield URL.build(scheme='https', host=bind_ip, port=port), scoped_client(ca), client_cert
    finally:
        try:
            if task is not None and not task.done() and loop.time() < expires:
                task.cancel()
            if task is not None:
                with suppress(asyncio.CancelledError):
                    await task
        finally:
            try:
                await runner.cleanup()
            finally:
                (client_folder / 'key.pem').unlink(missing_ok=True)
