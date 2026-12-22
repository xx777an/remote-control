"""UDP locator for the Windows auto-identity client; never authenticates a peer.

Use the exact configured local TLS IPv4 address to select one adapter. The
Windows adapter table is read-only. There is no other-adapter, global
broadcast, DNS or WAN fallback. Authenticate the returned endpoint before
use. A numeric locator must never be treated as proof of the TLS identity.
"""
import asyncio
from contextlib import suppress
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import re
import secrets
import socket
import struct
import sys

DISCOVERY_PORT = 49873
LOOPBACK = '127.0.0.1'
QUERY, REPLY = b'RCLD1Q', b'RCLD1R'
NUMERIC_QUERY, NUMERIC_REPLY = b'RCLD2Q', b'RCLD2R'
ANNOUNCE_QUERY, ANNOUNCE_REPLY = b'RCLD3Q', b'RCLD3R'
NONCE_SIZE = 16
PORT_SIZE = 2
RESERVED = bytes(PORT_SIZE)
DEFAULT_TIMEOUT = 0.65
MAX_TIMEOUT = 5
ATTEMPTS = 3
PRIVATE_LANS = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
REMOTE_LANS = PRIVATE_LANS + (IPv4Network('100.64.0.0/10'),)
# Winsock ws2ipdef.h; these options affect only the discovery socket.
IP_IFLIST, IP_ADD_IFLIST, IP_UNICAST_IF = 28, 29, 31


def _wire(code):
    if isinstance(code, str) and re.fullmatch(r'[0-9]{9}', code):
        return NUMERIC_QUERY, NUMERIC_REPLY, code.encode('ascii')
    if isinstance(code, str) and re.fullmatch(r'[A-Z2-7]{25}[AEIMQUY4]', code):
        return QUERY, REPLY, code.encode('ascii')
    raise ValueError('invalid discovery device code')


def _port(port, minimum=1):
    if type(port) is not int or not minimum <= port <= 65535:
        raise ValueError('invalid discovery port')
    return port


def _windows_addresses():
    """Read IPv4 address, contiguous subnet mask and interface index rows."""
    if sys.platform != 'win32':
        raise OSError('LAN interface lookup is only supported on Windows')
    import ctypes as c
    from ctypes.wintypes import BOOL, DWORD, WORD

    class Row(c.Structure):  # MIB_IPADDRROW
        _fields_ = [('address', DWORD), ('index', DWORD), ('mask', DWORD),
                    ('broadcast', DWORD), ('reassembly', DWORD),
                    ('unused', WORD), ('state', WORD)]

    class Table(c.Structure):  # MIB_IPADDRTABLE, flexible last member
        _fields_ = [('count', DWORD), ('rows', Row * 1)]

    get_table = c.WinDLL('iphlpapi.dll').GetIpAddrTable
    get_table.argtypes = (c.c_void_p, c.POINTER(DWORD), BOOL)
    get_table.restype = DWORD
    size = DWORD(0)
    buffer = None
    error = 122  # ERROR_INSUFFICIENT_BUFFER
    for _ in range(3):  # The table can grow between the size query and the read.
        error = get_table(buffer, c.byref(size), False)
        if error != 122 or not Table.rows.offset <= size.value <= 1024 * 1024:
            break
        buffer = c.create_string_buffer(size.value)
    if error:
        raise c.WinError(error)
    if buffer is None or len(buffer) < Table.rows.offset:
        raise OSError('invalid Windows IPv4 address table')
    count = DWORD.from_buffer(buffer).value
    if count > (len(buffer) - Table.rows.offset) // c.sizeof(Row):
        raise OSError('invalid Windows IPv4 address table')
    rows = (Row * count).from_buffer(buffer, Table.rows.offset)
    inactive = 0x0008 | 0x0040 | 0x0080  # disconnected, deleted, transient
    return [(socket.inet_ntoa(struct.pack('=I', row.address)),
             socket.inet_ntoa(struct.pack('=I', row.mask)), row.index)
            for row in rows if not row.state & inactive]


@dataclass(frozen=True)
class _LanScope:
    local: IPv4Address
    network: IPv4Network
    index: int

    def allows(self, sender):
        try:
            ip = IPv4Address(sender[0])
        except ValueError:
            return False
        return (sender[1] > 0 and ip in self.network
                and ip not in (self.local, self.network.network_address,
                               self.network.broadcast_address))


def _lan_scope(address):
    if not isinstance(address, str):
        raise ValueError('discovery requires a private IPv4 listener address')
    ip = IPv4Address(address)
    private = next((lan for lan in PRIVATE_LANS if ip in lan), None)
    if private is None:
        raise ValueError('discovery requires a private IPv4 listener address')
    matches = [(mask, index) for local, mask, index in _windows_addresses() if local == address]
    if len(matches) != 1:
        raise OSError('discovery requires an unambiguous local adapter for the listener address')
    mask, index = matches[0]
    try:
        network = IPv4Network((ip, mask), strict=False)
    except ValueError as exc:
        raise OSError('invalid discovery subnet mask') from exc
    if (str(network.netmask) != mask or not network.subnet_of(private) or network.prefixlen > 30
            or ip in (network.network_address, network.broadcast_address)
            or not 0 < index < (1 << 24)):
        raise OSError('listener address is not a usable private LAN host')
    return _LanScope(ip, network, index)


def _bound_udp(local, *, index=None, outgoing=False, broadcast=False, ttl=1):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setblocking(False)
        if sys.platform == 'win32':
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
        if index is not None:
            if outgoing:
                sock.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack('!I', index))
            sock.setsockopt(socket.IPPROTO_IP, IP_IFLIST, 1)
            sock.setsockopt(socket.IPPROTO_IP, IP_ADD_IFLIST, struct.pack('=I', index))
        if broadcast:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(local)
        return sock
    except BaseException:
        sock.close()
        raise


async def _datagram(sock, protocol_factory):
    try:
        return await asyncio.get_running_loop().create_datagram_endpoint(protocol_factory, sock=sock)
    except BaseException:
        sock.close()
        raise


class _Responder(asyncio.DatagramProtocol):
    def __init__(self, wire, port, scope, reply_socket, allow_remote=False):
        query, reply, code = wire
        self.query = query + code
        self.reply = reply + code
        self.code = code
        self.packet_size = len(self.query) + NONCE_SIZE + PORT_SIZE
        self.port = port.to_bytes(PORT_SIZE, 'big')
        self.scope = scope
        self.reply_socket = reply_socket
        self.allow_remote = allow_remote

    def _accepts(self, sender):
        if self.scope is None:
            return True
        if self.scope.allows(sender):
            return True
        if not self.allow_remote or sender[1] <= 0:
            return False
        try:
            ip = IPv4Address(sender[0])
        except ValueError:
            return False
        return ip != self.scope.local and any(ip in net for net in REMOTE_LANS)

    def connection_made(self, transport):
        self.transport = transport

    def _respond(self, response, sender):
        if self.scope is None:
            self.transport.sendto(response, sender)
        elif self._accepts(sender):
            # Nonblocking direct reply from the exact TLS address. If the
            # interface vanished or its queue is full, let the caller retry.
            with suppress(OSError):
                self.reply_socket.sendto(response, sender)

    def datagram_received(self, data, sender):
        if (len(data) == self.packet_size and data.startswith(self.query)
                and data.endswith(RESERVED)):
            self._respond(self.reply + data[len(self.query):-PORT_SIZE] + self.port, sender)
            return
        # RCLD3Q + nonce + 2 reserved zeros: the device code is not known yet.
        # Used by the Windows client when the user enters a LAN IPv4 address.
        if (len(data) == len(ANNOUNCE_QUERY) + NONCE_SIZE + PORT_SIZE
                and data.startswith(ANNOUNCE_QUERY) and data.endswith(RESERVED)):
            nonce = data[len(ANNOUNCE_QUERY):-PORT_SIZE]
            response = ANNOUNCE_REPLY + nonce + bytes((len(self.code),)) + self.code + self.port
            self._respond(response, sender)

    def connection_lost(self, exc):
        if self.reply_socket is not None:
            self.reply_socket.close()


class _Replies(asyncio.DatagramProtocol):
    def __init__(self, expected, allow_sender, conflict, found=None):
        self.expected = expected
        self.allow_sender = allow_sender
        self.conflict = conflict
        self.found = found
        self.endpoint = None

    def datagram_received(self, data, sender):
        if (len(data) == len(self.expected) + PORT_SIZE and data.startswith(self.expected)
                and not self.conflict.done() and self.allow_sender(sender)):
            port = int.from_bytes(data[-PORT_SIZE:], 'big')
            if port:
                endpoint = (sender[0], port)
                if self.endpoint is None:
                    self.endpoint = endpoint
                    if self.found is not None and not self.found.done():
                        self.found.set_result(None)
                elif self.endpoint != endpoint:
                    self.conflict.set_result(None)


async def start(*, code, address, port, discovery_port=DISCOVERY_PORT, remote=False):
    """Advertise the active TLS listener. Close the returned transport on shutdown."""
    wire, port = _wire(code), _port(port)
    discovery_port = _port(discovery_port, 0)
    scope = None if address == LOOPBACK else _lan_scope(address)
    reply_socket = None
    try:
        if scope is None:
            listener = _bound_udp((address, discovery_port))
        else:
            # Windows receives directed broadcasts on a wildcard bind. Leave
            # this socket receive-only and filter ingress to the chosen adapter
            # before binding; replies use a separate, explicitly bound socket.
            if remote:
                reply_socket = _bound_udp((address, 0), index=scope.index, outgoing=True, ttl=64)
                listener = _bound_udp(('0.0.0.0', discovery_port), index=scope.index, ttl=64)
            else:
                reply_socket = _bound_udp((address, 0), index=scope.index, outgoing=True)
                listener = _bound_udp(('0.0.0.0', discovery_port), index=scope.index)
        transport, _ = await _datagram(listener, lambda: _Responder(wire, port, scope, reply_socket, remote))
    except BaseException:
        if reply_socket is not None:
            reply_socket.close()
        raise
    return transport


async def resolve(code, *, listen_address, timeout=DEFAULT_TIMEOUT, target=None, peer_address=None):
    """Return an untrusted IPv4/TCP port hint; raise TimeoutError or OSError on failure.

    Only loopback fixtures can override the UDP query target. A valid locator
    reply is not proof of identity or consent to start a session. peer_address
    is an explicit cross-network IPv4 target (routed LAN/tailnet); it sends a
    unicast locator query instead of a subnet broadcast.
    """
    query_marker, reply_marker, code = _wire(code)
    if type(timeout) not in (int, float) or not 0 < timeout <= MAX_TIMEOUT:
        raise ValueError('invalid discovery timeout')
    if target is not None:
        if (listen_address != LOOPBACK or not isinstance(target, tuple)
                or len(target) != 2 or target[0] != LOOPBACK):
            raise ValueError('explicit discovery target must be loopback')
        _port(target[1])
    peer = None
    if peer_address is not None:
        peer_ip = IPv4Address(peer_address)
        if (str(peer_ip) != peer_address or peer_ip.is_loopback
                or not any(peer_ip in net for net in REMOTE_LANS)):
            raise ValueError('cross-network discovery requires a private/tailnet IPv4 peer')
        peer = str(peer_ip)
    scope = None if listen_address == LOOPBACK else _lan_scope(listen_address)
    if peer is not None:
        if scope is None:
            raise ValueError('cross-network discovery requires a LAN listen address')
        target = (peer, DISCOVERY_PORT)
        allow_sender = lambda sender: sender[0] == peer
    elif scope is None:
        target = target or (LOOPBACK, DISCOVERY_PORT)

        def allow_sender(sender):
            return sender == target
    else:
        target = (str(scope.network.broadcast_address), DISCOVERY_PORT)
        allow_sender = scope.allows
    nonce = secrets.token_bytes(NONCE_SIZE)
    loop = asyncio.get_running_loop()
    conflict = loop.create_future()
    found = loop.create_future()
    if peer is not None:
        sock = _bound_udp((listen_address, 0), index=scope.index, outgoing=True,
                          broadcast=False, ttl=64)
    elif scope is not None:
        sock = _bound_udp((listen_address, 0), index=scope.index, outgoing=True, broadcast=True)
    else:
        sock = _bound_udp((listen_address, 0), index=None, outgoing=False, broadcast=False)
    transport, replies = await _datagram(
        sock, lambda: _Replies(reply_marker + code + nonce, allow_sender, conflict, found))
    try:
        start_time = loop.time()
        query = query_marker + code + nonce + RESERVED
        for attempt in range(ATTEMPTS):
            until = start_time + timeout * (attempt + 1) / ATTEMPTS
            if loop.time() < until:
                transport.sendto(query, target)
                await asyncio.wait((conflict, found), timeout=max(0, until - loop.time()),
                                   return_when=asyncio.FIRST_COMPLETED)
            if conflict.done():
                raise OSError('ambiguous LAN discovery replies')
            if found.done() and replies.endpoint is not None:
                # Return as soon as a valid locator arrives; keep a very short grace
                # window for a conflicting second answer instead of burning the full
                # retry budget on every connection.
                await asyncio.wait((conflict,), timeout=0.02)
                if conflict.done():
                    raise OSError('ambiguous LAN discovery replies')
                return replies.endpoint
        if replies.endpoint is None:
            raise TimeoutError('no LAN discovery reply')
        return replies.endpoint
    finally:
        transport.close()
