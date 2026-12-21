"""Single-use authenticated loopback hand-off for an admitted broker channel."""
import asyncio
from hmac import compare_digest
import secrets
import socket

LOOPBACK = '127.0.0.1'
PROOF_SIZE = 32
MAX_LOCAL_HANDSHAKES = 4


def abort(writer):
    writer.transport.abort()


def nodelay(writer):
    """Keep the hand-off to a local tool from waiting on Nagle + delayed ACK."""
    try:
        sock = writer.get_extra_info('socket')
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except (OSError, ValueError, AttributeError):
        pass


async def rendezvous(announce, live, *, timeout=5):
    """Publish two independent proofs only on the inherited control pipe.

    Only the currently authorized broker may return a stream. The listener
    owns every candidate until it transfers one pair to its caller. Local
    peers without the proof get neither data nor the reciprocal proof.
    """
    a, b = secrets.token_bytes(PROOF_SIZE), secrets.token_bytes(PROOF_SIZE)
    while compare_digest(a, b):
        b = secrets.token_bytes(PROOF_SIZE)
    accepted = asyncio.get_running_loop().create_future()
    clients = {}
    winner = None
    returned = False
    listener = None

    async def verify(reader, writer):
        nonlocal winner
        try:
            async with asyncio.timeout(min(1, timeout)):
                observed = await reader.readexactly(PROOF_SIZE)
                if accepted.done() or winner is not None or not live() or not compare_digest(observed, a):
                    return
                winner = writer
                nodelay(writer)
                writer.write(b)
                await writer.drain()
                if accepted.done() or not live():
                    return
                accepted.set_result((reader, writer))
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            if not accepted.done() or accepted.cancelled() or winner is not writer:
                abort(writer)
                if winner is writer:
                    winner = None
            clients.pop(writer, None)

    def connect(reader, writer):
        endpoint = writer.get_extra_info('peername')
        if (not endpoint or endpoint[0] != LOOPBACK or not live() or accepted.done()
                or len(clients) >= MAX_LOCAL_HANDSHAKES):
            abort(writer)
            return
        clients[writer] = asyncio.create_task(verify(reader, writer))

    try:
        async with asyncio.timeout(timeout):
            if not live():
                raise ConnectionError('session closed')
            listener = await asyncio.start_server(connect, LOOPBACK, 0, backlog=MAX_LOCAL_HANDSHAKES)
            address, port = listener.sockets[0].getsockname()
            if address != LOOPBACK or not live():
                raise ConnectionError('session closed')
            await announce(dict(port=port, a=a.hex(), b=b.hex()))
            streams = await accepted
            if not live():
                raise ConnectionError('session closed')
            returned = True
            return streams
    finally:
        if listener is not None:
            listener.close()
        for writer, task in tuple(clients.items()):
            if writer is not winner or not returned:
                abort(writer)
                task.cancel()
        if not returned and winner is not None:
            abort(winner)
        if not accepted.done():
            accepted.cancel()
