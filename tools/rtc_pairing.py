"""Pinned mutual TLS admission for a versioned RTC session (no legacy fallback)."""
import asyncio
import hashlib
import re
import ssl
from contextlib import suppress


OPEN = b'RTC-S9.1-OPEN'
READY = b'RTC-S9.1-READY'
AUTH_OPEN = b'RTC-S9.1-AUTH'
AUTH_READY = b'RTC-S9.1-GRANT'
TIMEOUT = 5
APPROVAL_TIMEOUT = 30


def _pin(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-fA-F]{64}', value):
        raise ValueError('a SHA-256 leaf certificate fingerprint is required')
    return value.lower()


def _context(config, *, server):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=config.ca)
    ctx.load_cert_chain(config.cert, config.key)
    return ctx


def _peer_pin(writer):
    tls = writer.get_extra_info('ssl_object')
    cert = tls.getpeercert(binary_form=True) if tls else None
    if not cert:
        raise ssl.SSLError('missing TLS peer certificate')
    return hashlib.sha256(cert).hexdigest()


async def _expect(reader, marker):
    try:
        received = await reader.readexactly(len(marker))
    except asyncio.IncompleteReadError as exc:
        raise ConnectionError('RTC admission closed before confirmation') from exc
    if received != marker:
        raise ConnectionError('unexpected RTC admission protocol')


async def _close(writer):
    writer.close()
    with suppress(OSError, TimeoutError):
        await writer.wait_closed()


async def _authorize(reader, peer, password, authorize):
    # Any early application byte or EOF invalidates the pending request.
    decision = asyncio.create_task(authorize(peer, password))
    disconnected = asyncio.create_task(reader.read(1))
    try:
        async with asyncio.timeout(APPROVAL_TIMEOUT):
            await asyncio.wait((decision, disconnected), return_when=asyncio.FIRST_COMPLETED)
        return not disconnected.done() and not reader.at_eof() and decision.result() is True
    finally:
        for task in (decision, disconnected):
            task.cancel()
        await asyncio.gather(decision, disconnected, return_exceptions=True)


async def listen(address, port, config, allowed_pins, application, *, authorize=None):
    """Dispatch only after TLS, allowlist and application protocol checks."""
    if isinstance(allowed_pins, (str, bytes)):
        raise TypeError('expected a collection of paired fingerprints')
    pins = frozenset(map(_pin, allowed_pins))
    if not pins:
        raise ValueError('no devices paired')
    ctx = _context(config, server=True)

    async def accept(reader, writer):
        try:
            try:
                async with asyncio.timeout(TIMEOUT):
                    peer = _peer_pin(writer)
                    if peer not in pins:
                        return
                    await _expect(reader, OPEN if authorize is None else AUTH_OPEN)
                    if authorize is not None:
                        mode = await reader.readexactly(1)
                        if mode not in (b'P', b'A'):
                            return
                        raw = await reader.readexactly(6) if mode == b'P' else None
                        if raw is not None and not raw.isdigit():
                            return
                if authorize is not None and not await _authorize(reader, peer, None if raw is None else raw.decode('ascii'), authorize):
                    return
                async with asyncio.timeout(TIMEOUT):
                    writer.write(READY if authorize is None else AUTH_READY)
                    await writer.drain()
            except (OSError, asyncio.IncompleteReadError):
                return
            await application(reader, writer, peer)
        finally:
            await _close(writer)

    return await asyncio.start_server(accept, address, port, ssl=ctx,
                                      ssl_handshake_timeout=TIMEOUT, ssl_shutdown_timeout=2)


async def connect(address, port, config, server_name, expected_pin, *, authorization=None):
    """Return streams only after the pinned host acknowledges admission."""
    pin = _pin(expected_pin)
    request = OPEN
    if authorization is not None:
        password, = authorization
        if password is not None and (not isinstance(password, str) or not re.fullmatch('[0-9]{6}', password)):
            raise ValueError('expected a six-digit RTC password')
        request = AUTH_OPEN + (b'A' if password is None else b'P' + password.encode('ascii'))
    if not isinstance(server_name, str) or not server_name:
        raise ValueError('server certificate name is required')
    ctx = _context(config, server=False)
    writer = None
    try:
        async with asyncio.timeout(TIMEOUT):
            reader, writer = await asyncio.open_connection(
                address, port, ssl=ctx, server_hostname=server_name,
                ssl_handshake_timeout=TIMEOUT, ssl_shutdown_timeout=2)
            if _peer_pin(writer) != pin:
                raise ssl.SSLError('unexpected RTC host certificate')
            writer.write(request)
            await writer.drain()
        async with asyncio.timeout(TIMEOUT if authorization is None else APPROVAL_TIMEOUT + TIMEOUT):
            await _expect(reader, READY if authorization is None else AUTH_READY)
        return reader, writer
    except BaseException:
        if writer is not None:
            await _close(writer)
        raise
