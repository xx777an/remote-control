"""Nine-digit frontend for the same managed engine; the Go child owns all LAN TLS."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
from contextlib import suppress

import itertools
import os
import re
import socket
import struct
import sys
import time
import threading
import urllib.request
from types import SimpleNamespace
from weakref import WeakKeyDictionary

import pywintypes
import udp_tunnel
from lan_auto_identity import operator, private_handle

from lan_backend import (AUDIO, Backend, CHANNELS, CLIPBOARD, DISCOVERY_TIMEOUT, DROP,
                         ENGINE_GRACE, INPUT_CHANNEL, Lease, LOOPBACK, TIMEOUT, WIRE_ERRORS, abort,
                         auto_address, device_metadata, device_name_bytes, dscp, expect, port,
                         read_commands, relay)
from lan_numeric_bridge import rendezvous
from lan_numeric_ipc import BrokerPipe
from lan_numeric_state import NumericState, valid_locator, valid_pin


STORE_ERRORS = (OSError, ValueError, pywintypes.error)
UDP_PORT = 8861
UDP_TUNNEL_PORT = 8862
ENGINE_IDLE_TTL = 20.0


def _view_udp_endpoint(lease):
    endpoint = getattr(lease, 'udp_endpoint', None)
    if endpoint:
        return endpoint
    host = getattr(lease, 'host_address', None)
    if host and not lease.incoming and not getattr(lease, 'relay_mode', False):
        return ('[%s]:%d' if ':' in host else '%s:%d') % (host, UDP_PORT)
    return None


def tunnel_log(msg):
    try:
        folder = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
                              'yuankong', 'logs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'udp-tunnel.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


def relay_log(msg):
    try:
        folder = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
                              'yuankong', 'logs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'relay-debug.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


def udp_token_for(a, b):
    lo, hi = sorted((str(a).lower(), str(b).lower()))
    return hashlib.sha256(('rtc-udp-v1|' + lo + '|' + hi).encode('ascii')).hexdigest()


REMOTE_NETWORKS = tuple(map(ipaddress.IPv4Network, (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10')))


def valid_peer_address(value):
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    if str(addr) != value:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return (not addr.is_loopback and not addr.is_multicast
                and not addr.is_unspecified and any(addr in net for net in REMOTE_NETWORKS))
    if addr.ipv4_mapped is not None or getattr(addr, 'scope_id', None) is not None:
        return False
    if addr.is_loopback or addr.is_multicast or addr.is_unspecified or addr.is_link_local or addr.is_site_local:
        return False
    return addr.is_private or addr.is_global


def _dual_stack_udp_socket(port=0):
    """AF_INET6 UDP socket that also sends/receives IPv4 as ::ffff:a.b.c.d."""
    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(('::', port))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def _udp_sockaddr(host, port):
    """Sockaddr tuple for a dual-stack UDP socket; IPv4 becomes v4-mapped IPv6."""
    port = int(port)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 4:
            return ('::ffff:' + str(ip), port, 0, 0)
        if ip.ipv4_mapped is not None:
            return ('::ffff:' + str(ip.ipv4_mapped), port, 0, 0)
        return (str(ip), port, 0, 0)
    infos = socket.getaddrinfo(host, port, socket.AF_INET6, socket.SOCK_DGRAM, 0, socket.AI_V4MAPPED)
    for info in infos:
        sa = info[4]
        if len(sa) >= 4:
            return (sa[0], port, sa[2], sa[3])
        return (sa[0], port, 0, 0)
    raise OSError('cannot resolve UDP endpoint')


def _udp_peer(addr):
    """Canonical (ip, port) from a v4 or v6-capable socket address tuple."""
    ip = ipaddress.ip_address(addr[0])
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip), int(addr[1])


def _relay_peer_endpoint(data):
    """Parse legacy IPv4 'P' or extended IPv6 'Q' relay endpoint announcement."""
    if len(data) < 20 or data[:4] != UDP_RELAY_MAGIC:
        return None
    if data[4:5] == b'P':
        ip = socket.inet_ntoa(data[14:18])
        port = int.from_bytes(data[18:20], 'big')
    elif data[4:5] == b'Q':
        if len(data) < 32:
            return None
        ip = socket.inet_ntop(socket.AF_INET6, data[14:30])
        port = int.from_bytes(data[30:32], 'big')
    else:
        return None
    if not 0 < port <= 65535:
        return None
    try:
        ipa = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if ipa.is_link_local or ipa.is_unspecified or ipa.is_multicast:
        return None
    return ip, port


try:
    import rtc_server_config as _server_cfg
except Exception:
    _server_cfg = None
_SERVER_CFG = _server_cfg.cached_config() if _server_cfg else {}


def _parse_relay_nodes(text):
    nodes = []
    for line in (text or '').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        host, port = line, '9083'
        if line.startswith('[') and ']' in line:
            host, rest = line[1:].split(']', 1)
            if rest.startswith(':') and rest[1:].isdigit():
                port = rest[1:]
        elif line.count(':') == 1 and line.rsplit(':', 1)[1].isdigit():
            host, port = line.rsplit(':', 1)
        nodes.append((host, port))
    return nodes


_DIRECTORY_ENV = os.environ.get('RTC_DIRECTORY_URL', '')
if _DIRECTORY_ENV:
    DIRECTORY_BASES = [s.strip().rstrip('/') for s in _DIRECTORY_ENV.split(',') if s.strip()]
elif _SERVER_CFG.get('directory'):
    DIRECTORY_BASES = [str(_SERVER_CFG['directory']).rstrip('/')]
else:
    DIRECTORY_BASES = []
_DIRECTORY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DIR_TOKEN = os.environ.get('RTC_DIRECTORY_TOKEN', '') or str(_SERVER_CFG.get('directory_token') or '')


def _load_relay_nodes():
    env = os.environ.get('RTC_RELAY_ENDPOINTS', '')
    if env:
        return [tuple((x.split(':') + ['9083'])[:2]) for x in env.split(',') if x.strip()]
    cfg_nodes = _SERVER_CFG.get('relay') or []
    if cfg_nodes:
        out = []
        for item in cfg_nodes:
            text = ':'.join(str(x) for x in item) if isinstance(item, (list, tuple)) else str(item)
            out.extend(_parse_relay_nodes(text))
        if out:
            return out
    return []


RELAY_ENDPOINTS = _load_relay_nodes()


def _directory_request(path, payload=None, timeout=2.0):
    last = None
    headers = {'X-Dir-Token': _DIR_TOKEN} if _DIR_TOKEN else {}
    for base in DIRECTORY_BASES:
        try:
            if _server_cfg is not None:
                fp = _server_cfg.tls_fingerprint() if hasattr(_server_cfg, 'tls_fingerprint') else ''
                if payload is not None:
                    return _server_cfg.http_json(base + path, method='POST', headers=headers,
                                                 payload=payload, timeout=timeout, fingerprint=fp)
                return _server_cfg.http_json(base + path, method='GET', headers=headers,
                                             timeout=timeout, fingerprint=fp)
            req = urllib.request.Request(base + path)
            if _DIR_TOKEN:
                req.add_header('X-Dir-Token', _DIR_TOKEN)
            if payload is not None:
                data = json.dumps(payload).encode('utf-8')
                req.data = data
                req.add_header('Content-Type', 'application/json')
            else:
                req.method = 'GET'
            with _DIRECTORY_OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as exc:
            last = exc
    raise last if last is not None else OSError('no directory endpoint')


async def _pipe_pair(reader, writer, other_reader, other_writer):
    async def one(a, b):
        try:
            while True:
                data = await a.read(65536)
                if not data:
                    break
                b.write(data)
                await b.drain()
        except (OSError, asyncio.CancelledError):
            pass
    t1 = asyncio.create_task(one(reader, other_writer))
    t2 = asyncio.create_task(one(other_reader, writer))
    t1.add_done_callback(lambda _: t2.cancel() if not t2.done() else None)
    t2.add_done_callback(lambda _: t1.cancel() if not t1.done() else None)
    await asyncio.gather(t1, t2, return_exceptions=True)
    for w in (writer, other_writer):
        with suppress(Exception):
            w.close()


UDP_RELAY_MAGIC = b'RTCU'


class _UdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, callback):
        self.callback = callback
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.callback(data, addr)

    def error_received(self, exc):
        pass


async def _udp_relay_endpoints():
    out, seen = [], set()
    for host, port in RELAY_ENDPOINTS:
        try:
            infos = await asyncio.to_thread(
                socket.getaddrinfo, host, int(port), socket.AF_UNSPEC, socket.SOCK_DGRAM)
        except OSError:
            continue
        for info in infos:
            try:
                addr = _udp_peer((info[4][0], info[4][1]))
            except ValueError:
                continue
            if addr not in seen:
                seen.add(addr)
                out.append(addr)
    return out


def _udp_relay_header(kind, code):
    return UDP_RELAY_MAGIC + kind + str(code).encode('ascii')


_UDP_AUTH_MAGIC = b'RTCV'


def _relay_secret():
    env_secret = os.environ.get('RTC_RELAY_SECRET', '')
    if env_secret:
        return env_secret.encode('ascii')
    cfg_secret = str(_SERVER_CFG.get('relay_secret') or '')
    if cfg_secret:
        return cfg_secret.encode('ascii')
    return None

def _relay_auth_suffix(role, code):
    secret = _relay_secret()
    if not secret:
        return ''
    ts = str(int(time.time()))
    mac = hmac.new(secret, ('%s:%s:%s' % (role, code, ts)).encode('ascii'), hashlib.sha256).hexdigest()[:32]
    return ' %s %s' % (ts, mac)


def _udp_relay_packet(kind, code, payload=b''):
    secret = _relay_secret()
    raw_code = str(code).encode('ascii')
    if secret:
        ts = int(time.time())
        mac = hmac.new(secret, b'U:' + kind + b':' + raw_code + b':' + str(ts).encode('ascii'),
                       hashlib.sha256).digest()[:16]
        return _UDP_AUTH_MAGIC + kind + raw_code + struct.pack('!I', ts) + mac + payload
    return UDP_RELAY_MAGIC + kind + raw_code + payload


_relay_fail_until = {}
_relay_rr = itertools.count()


def _relay_order():
    now = time.monotonic()
    good = [ep for ep in RELAY_ENDPOINTS if _relay_fail_until.get(ep, 0.0) <= now]
    bad = [ep for ep in RELAY_ENDPOINTS if _relay_fail_until.get(ep, 0.0) > now]
    return good + bad


def _relay_mark(ep, ok):
    if ok:
        _relay_fail_until.pop(ep, None)
    else:
        _relay_fail_until[ep] = time.monotonic() + 10.0


P2P_PUNCH = b'PNCH'


def _p2p_disabled():
    if os.environ.get('RTC_NO_P2P') == '1':
        return True
    return os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'nop2p.flag'))


def _tune_udp(transport):
    try:
        sock = transport.get_extra_info('socket')
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
    except (AttributeError, OSError):
        pass


class UdpRelayHost:
    """Host-side backend UDP proxy: relays viewer packets to 127.0.0.1:8861 and back.

    Starts from the outbound-only relay socket; once the relay tells it the
    controller's observed UDP endpoint it also punches a direct P2P path.
    """
    def __init__(self, code, target=(LOOPBACK, UDP_PORT)):
        self.code = str(code)
        self.target = target
        self.endpoints = []
        self.endpoint = None
        self.relay_proto = self.relay_transport = None
        self.local_proto = self.local_transport = None
        self.link_addr = None
        self.peer_addr = None
        self.direct = False
        self.closed = False
        self.task = None
        self.punch_task = None
        self.hdr = _udp_relay_header(b'H', self.code)

    async def start(self):
        loop = asyncio.get_running_loop()
        self.endpoints = await _udp_relay_endpoints()
        self.endpoint = self.endpoints[0] if self.endpoints else None
        self.relay_proto = _UdpProtocol(self._on_relay)
        self.relay_transport, _ = await loop.create_datagram_endpoint(
            lambda: self.relay_proto, sock=_dual_stack_udp_socket(0))
        _tune_udp(self.relay_transport)
        self.local_proto = _UdpProtocol(self._on_local)
        self.local_transport, _ = await loop.create_datagram_endpoint(
            lambda: self.local_proto, local_addr=(LOOPBACK, 0))
        _tune_udp(self.local_transport)
        self._register()
        self.task = asyncio.create_task(self._keepalive())

    def _register(self):
        if not self.endpoint:
            return
        pkt = _udp_relay_packet(b'H', self.code)
        for ep in self.endpoints:
            with suppress(Exception):
                self.relay_transport.sendto(pkt, _udp_sockaddr(ep[0], ep[1]))

    async def _keepalive(self):
        while not self.closed:
            await asyncio.sleep(10.0)
            self._register()

    async def _punch_loop(self):
        try:
            while not self.closed:
                if self.peer_addr is not None and not self.direct:
                    with suppress(Exception):
                        self.relay_transport.sendto(P2P_PUNCH, self.peer_addr)
                await asyncio.sleep(0.15)
        except asyncio.CancelledError:
            pass

    def _on_relay(self, data, addr):
        if len(data) >= 4 and data[:4] == UDP_RELAY_MAGIC:
            peer = _relay_peer_endpoint(data)
            if peer is not None:
                try:
                    target = _udp_sockaddr(peer[0], peer[1])
                except OSError:
                    return
                if self.peer_addr is None or _udp_peer(target) != _udp_peer(self.peer_addr):
                    self.peer_addr = target
                    self.direct = False
                    if not _p2p_disabled() and (self.punch_task is None or self.punch_task.done()):
                        self.punch_task = asyncio.create_task(self._punch_loop())
            return
        if data == P2P_PUNCH:
            return
        if self.peer_addr is not None and _udp_peer(addr) == _udp_peer(self.peer_addr):
            if not self.direct:
                self.direct = True
                relay_log('p2p host direct peer=%s:%d' % _udp_peer(addr))
        else:
            self.direct = False
        self.link_addr = addr
        with suppress(Exception):
            self.local_transport.sendto(data, self.target)

    def _on_local(self, data, addr):
        if self.link_addr is None:
            return
        with suppress(Exception):
            self.relay_transport.sendto(data, self.link_addr)

    async def close(self):
        self.closed = True
        for task in (self.task, self.punch_task):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.task = self.punch_task = None
        for tr in (self.relay_transport, self.local_transport):
            if tr is not None:
                with suppress(Exception):
                    tr.close()
        self.relay_transport = self.local_transport = None


class UdpViewerRelay:
    """Controller-side backend UDP proxy: viewer -> local 127.0.0.1 port.

    Tries direct UDP P2P to the host endpoint learned from the relay; falls back
    to sending C-wrapped packets through the relay when direct times out.
    """
    def __init__(self, code):
        self.code = str(code)
        self.endpoints = []
        self.endpoint = None
        self.viewer_proto = self.viewer_transport = None
        self.relay_proto = self.relay_transport = None
        self.viewer_addr = None
        self.port = 0
        self.hdr = _udp_relay_header(b'C', self.code)
        self.host_peer = None
        self.direct_target = None
        self.direct_ok = False
        self.direct_since = 0.0
        self.last_host_rx = 0.0
        self.retry_after = 0.0
        self.p2p_fails = 0
        self.p2p_enabled = not _p2p_disabled()
        self.tick_task = None

    async def start(self):
        loop = asyncio.get_running_loop()
        self.endpoints = await _udp_relay_endpoints()
        for ep in self.endpoints:
            try:
                async with asyncio.timeout(0.5):
                    r, w = await asyncio.open_connection(ep[0], ep[1])
                    w.close()
                    with suppress(Exception):
                        await w.wait_closed()
                self.endpoint = ep
                break
            except (OSError, asyncio.TimeoutError):
                continue
        if self.endpoint is None and self.endpoints:
            self.endpoint = self.endpoints[-1]
        self.viewer_proto = _UdpProtocol(self._on_viewer)
        self.viewer_transport, _ = await loop.create_datagram_endpoint(
            lambda: self.viewer_proto, local_addr=(LOOPBACK, 0))
        _tune_udp(self.viewer_transport)
        self.port = self.viewer_transport.get_extra_info('sockname')[1]
        self.relay_proto = _UdpProtocol(self._on_relay)
        self.relay_transport, _ = await loop.create_datagram_endpoint(
            lambda: self.relay_proto, sock=_dual_stack_udp_socket(0))
        _tune_udp(self.relay_transport)
        self.tick_task = asyncio.create_task(self._tick())

    async def _tick(self):
        try:
            while True:
                await asyncio.sleep(0.25)
                now = time.monotonic()
                if self.direct_target is not None:
                    if not self.direct_ok and now - self.direct_since > 3.0:
                        self._direct_failed('timeout')
                    elif self.direct_ok and now - self.last_host_rx > 8.0:
                        self._direct_failed('silent')
        except asyncio.CancelledError:
            pass

    def _direct_failed(self, reason):
        relay_log('p2p controller direct failed (%s) -> relay' % reason)
        self.direct_target = None
        self.direct_ok = False
        self.p2p_fails += 1
        if self.p2p_fails >= 2:
            self.p2p_enabled = False
        else:
            self.retry_after = time.monotonic() + 5.0

    def _on_viewer(self, data, addr):
        self.viewer_addr = addr
        if self.relay_transport is None:
            return
        if self.direct_target is not None:
            with suppress(Exception):
                self.relay_transport.sendto(data, self.direct_target)
        elif self.endpoint is not None:
            with suppress(Exception):
                self.relay_transport.sendto(_udp_relay_packet(b'C', self.code, data),
                                            _udp_sockaddr(self.endpoint[0], self.endpoint[1]))

    def _on_relay(self, data, addr):
        if len(data) >= 4 and data[:4] == UDP_RELAY_MAGIC:
            peer = _relay_peer_endpoint(data)
            if peer is not None:
                try:
                    target = _udp_sockaddr(peer[0], peer[1])
                except OSError:
                    return
                self.host_peer = _udp_peer(target)
                now = time.monotonic()
                if (self.p2p_enabled and not self.direct_ok and self.direct_target is None
                        and now >= self.retry_after):
                    self.direct_target = target
                    self.direct_since = now
                    self.last_host_rx = now
                    relay_log('p2p controller try %s:%d' % self.host_peer)
            return
        if data == P2P_PUNCH:
            if self.direct_target is not None:
                self.last_host_rx = time.monotonic()
            return
        now = time.monotonic()
        if self.direct_target is not None:
            if self.endpoint is None or _udp_peer(addr) != tuple(self.endpoint):
                if not self.direct_ok:
                    self.direct_ok = True
                    relay_log('p2p controller direct ok %s:%d' % _udp_peer(addr))
                self.last_host_rx = now
        if self.viewer_addr is not None and self.viewer_transport is not None:
            with suppress(Exception):
                self.viewer_transport.sendto(data, self.viewer_addr)

    async def close(self):
        for task in (self.tick_task,):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.tick_task = None
        for tr in (self.viewer_transport, self.relay_transport):
            if tr is not None:
                with suppress(Exception):
                    tr.close()
        self.viewer_transport = self.relay_transport = None


def comparison(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Z2-7]{25}[AEIMQUY4]', value) is not None


def event_id(value):
    return type(value) is int and 1 <= value <= 2147483647


class NumericBackend(Backend):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.broker = self.state = self.local_pin = None
        self.password_request = None
        self.password_revision = self.outbound = self.inbound = 0
        self.failure = None
        self.ids = itertools.count(1)
        self.clipboard_streams = WeakKeyDictionary()
        # A just-closed host session leaves its capture/input workers warm for a short
        # while, so a rapid reconnect skips the ~2 s interpreter + encoder cold start.
        # The engine is still closed on timeout, backend exit, or another peer's session.
        self.idle_engine = None
        self.idle_sources = None
        self.idle_engine_task = None

        self.enabled_channels = set(range(len(CHANNELS)))
        for number, feature in ((CLIPBOARD, cfg.clipboard), (AUDIO, cfg.audio), (DROP, cfg.drop)):
            if feature:
                self.enabled_channels.add(number)

    def active(self, lease):
        return self.lease is lease and not lease.closed and not self.stopping

    def new_lease(self, *, incoming, generation):
        lease = Lease(None, None, incoming=incoming, managed=self.cfg.engine is not None)
        lease.generation = generation
        lease.request = lease.metadata = lease.prompt = None
        lease.phase = 'pending'
        lease.published = False
        lease.sent = incoming
        lease.opened = asyncio.Event()
        lease.udp_tunnel = None
        lease.host_udp_tunnel = None
        lease.peer_address = None
        lease.relay_mode = False
        lease.relay_server = None
        lease.udp_relay_host = None
        lease.udp_viewer_relay = None
        lease.udp_endpoint = None
        self.lease = lease
        return lease

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        def complete(t):
            if not t.cancelled() and t.exception() is not None and self.failure is not None and not self.failure.done():
                self.failure.set_result(t.exception())
        task.add_done_callback(complete)
        return task

    def cancel_idle_timer(self):
        task = self.idle_engine_task
        self.idle_engine_task = None
        if task is not None and not task.done():
            task.cancel()

    async def expire_idle_engine(self, engine):
        try:
            await asyncio.sleep(ENGINE_IDLE_TTL)
        except asyncio.CancelledError:
            return
        if self.idle_engine is engine:
            self.idle_engine = None
            self.idle_sources = None
            self.idle_engine_task = None
            with suppress(Exception):
                await asyncio.to_thread(engine.close)

    async def close_idle_engine(self):
        self.cancel_idle_timer()
        engine, sources = self.idle_engine, self.idle_sources
        self.idle_engine = self.idle_sources = None
        if engine is not None:
            with suppress(Exception):
                await asyncio.to_thread(engine.close)

    async def settle(self, lease):
        if self.lease is not lease or lease is None:
            return
        lease.revoke()
        task = lease.task
        if task is not None and task is not asyncio.current_task():
            if not task.done() and not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        try:
            await asyncio.gather(*lease.children, return_exceptions=True)
            if lease.drop_slot is not None:
                lease.drop_slot.clear()
            for server in lease.listeners:
                await server.wait_closed()
            if lease.host_udp_tunnel is not None:
                await lease.host_udp_tunnel.close()
                lease.host_udp_tunnel = None
            if lease.udp_tunnel is not None:
                await lease.udp_tunnel.close()
                lease.udp_tunnel = None
            if lease.relay_server is not None:
                lease.relay_server.close()
                await lease.relay_server.wait_closed()
                lease.relay_server = None
            if lease.udp_viewer_relay is not None:
                await lease.udp_viewer_relay.close()
                lease.udp_viewer_relay = None
            if lease.udp_relay_host is not None:
                await lease.udp_relay_host.close()
                lease.udp_relay_host = None
            if lease.engine is not None:
                engine, lease.engine = lease.engine, None
                keep = (not self.stopping and lease.incoming and self.cfg.engine is not None
                        and engine.healthy() and getattr(engine, 'http', None) is not None)
                if keep:
                    # Restore any temporary display layout at once, but leave the capture
                    # and input workers alive briefly for a fast reconnect.
                    with suppress(Exception):
                        await asyncio.to_thread(engine.restore_display)
                    await self.close_idle_engine()
                    self.idle_engine, self.idle_sources = engine, lease.sources
                    self.idle_engine_task = asyncio.create_task(self.expire_idle_engine(engine))
                else:
                    await asyncio.to_thread(engine.close)
        finally:
            self.lease = None
            if not self.stopping:
                self.event('CLOSED', lease.generation)

    async def send_lease(self, lease, op, **fields):
        await self.broker.send(op, generation=lease.generation, **fields)

    async def stop_lease(self, lease, error=None):
        if not self.active(lease):
            return
        if error:
            self.event('ERROR', lease.generation, error)
        lease.revoke()
        if lease.task is not None and lease.task is not asyncio.current_task() and not lease.task.done():
            lease.task.cancel()
        if lease.sent:
            await self.send_lease(lease, 'end')
        else:
            await self.settle(lease)

    async def apply_password(self, revision, record, enabled, failed=False):
        serial = next(self.ids)
        self.password_request = (revision, serial, 'apply', enabled, failed)
        await self.broker.send('password', id=serial, registration=record)

    async def set_password(self, revision, pwd):
        if pwd == '-':
            await self.apply_password(revision, '', False)
            return
        try:
            stored = self.state.registration(pwd)
        except STORE_ERRORS:
            await self.apply_password(revision, '', False, True)
            return
        if stored is not None:
            await self.apply_password(revision, stored, True)
            return
        # Disarm the previous password before persisting a replacement.
        await self.broker.send('password', id=next(self.ids), registration='')
        serial = next(self.ids)
        self.password_request = (revision, serial, 'register', pwd, False)
        await self.broker.send('register', id=serial, password=pwd)

    async def password_receipt(self, msg):
        serial = msg.get('id')
        if not event_id(serial):
            raise ConnectionError('invalid password receipt')
        if self.password_request is None or serial != self.password_request[1]:
            return
        revision, _, phase, value, failed = self.password_request
        kind = msg['event']
        if phase == 'register':
            if kind == 'registration':
                record = msg.get('registration')
                try:
                    self.state.save_registration(value, record)
                except STORE_ERRORS:
                    await self.apply_password(revision, '', False, True)
                else:
                    await self.apply_password(revision, record, True)
            elif kind == 'error' and msg.get('op') == 'register':
                await self.apply_password(revision, '', False, True)
            else:
                raise ConnectionError('invalid registration receipt')
        else:
            if kind == 'password_applied' and msg.get('enabled', False) is value:
                pass
            elif kind == 'password_failed':
                failed = True
            else:
                raise ConnectionError('invalid password apply receipt')
            self.password_request = None
            if failed:
                self.event('PASSWORD_FAILED', revision)
            else:
                self.event('PASSWORD_APPLIED', revision, int(value))

    async def command(self, words):
        action = words[0] if words else ''
        g = int(words[1]) if len(words) >= 2 and re.fullmatch(r'[1-9][0-9]{0,9}', words[1]) else 0
        if not event_id(g):
            raise ConnectionError('invalid UI generation')
        lease = self.lease
        if action == 'PASSWORD' and len(words) == 3 and (words[2] == '-' or re.fullmatch(r'[0-9]{6}', words[2])):
            if g > self.password_revision:
                self.password_revision = g
                await self.set_password(g, words[2])
        elif action == 'CONNECT' and len(words) in (4, 5, 6) and g % 2 == 0:
            if g <= self.outbound:
                return
            self.outbound = g
            code, pwd = words[2:4]
            chosen = words[4] if len(words) >= 5 and words[4] != '-' else None
            peer_address = words[5] if len(words) == 6 else None
            error = None
            if lease is not None:
                error = 'BUSY'
            elif not valid_locator(code) or code == self.cfg.device_code:
                error = 'UNKNOWN_DEVICE'
            elif (chosen is not None and not valid_pin(chosen)) or (pwd != '-' and not re.fullmatch(r'[0-9]{6}', pwd)):
                error = 'BAD_COMMAND'
            elif peer_address is not None and not valid_peer_address(peer_address):
                error = 'BAD_COMMAND'
            else:
                try:
                    bound = self.state.expected(code)
                except STORE_ERRORS:
                    error = 'TRUST_STORE'
                else:
                    if chosen is not None and bound is not None and chosen != bound:
                        error = 'NOT_ADMITTED'
            if error:
                self.event('ERROR', g, error)
                self.event('CLOSED', g)
                return
            lease = self.new_lease(incoming=False, generation=g)
            lease.request = (code, chosen or bound)
            lease.peer_address = peer_address
            lease.task = self.spawn(self.resolve_and_dial(lease, pwd))
        elif action in ('END', 'HOST_READY', 'VIEW_READY', 'CONFIRM', 'REJECT'):
            if lease is None or lease.generation != g or not self.active(lease):
                return
            if action == 'END' and len(words) == 2:
                await self.stop_lease(lease)
            elif action == 'HOST_READY' and len(words) == 2 and lease.phase == 'host_staged':
                lease.phase = 'host_starting'
                lease.task = self.spawn(self.start_host_engine(lease))
            elif action == 'VIEW_READY' and len(words) == 2 and lease.phase == 'view_staged':
                lease.phase = 'view_ready'
                await self.send_lease(lease, 'view_ready')
            elif action in ('CONFIRM', 'REJECT'):
                if (lease.prompt is None or len(words) != (4 if action == 'CONFIRM' else 3)
                        or words[2] != str(lease.prompt)):
                    return
                if (action == 'CONFIRM' and not comparison(words[3])) or (action == 'REJECT' and not lease.incoming):
                    return
                serial, lease.prompt = lease.prompt, None
                await self.send_lease(lease, action.lower(), id=serial,
                                      **({'comparison': words[3]} if action == 'CONFIRM' else {}))
        else:
            raise ConnectionError('invalid numeric UI command')

    async def directory_loop(self, port, port6=None):
        payload = {'code': self.cfg.device_code, 'address': self.cfg.listen[0], 'port': int(port)}
        try:
            raw_name = getattr(self, 'device_name', None)
            name = raw_name.decode('utf-8') if isinstance(raw_name, (bytes, bytearray)) else str(raw_name or '')
            name = name.strip()
            if name:
                payload['name'] = name
        except Exception:
            pass
        if port6 and getattr(self.cfg, 'listen6', None):
            payload.update(address6=self.cfg.listen6, port6=int(port6))
        try:
            import rtc_wake
            mac = rtc_wake.local_mac()
            if mac:
                payload.update(wake_mac=mac, wake_token=rtc_wake.wake_token())
        except Exception:
            pass
        while not self.stopping:
            try:
                await asyncio.to_thread(_directory_request, '/register', payload)
            except Exception:
                pass
            await asyncio.sleep(30)

    async def directory_resolve(self, code):
        try:
            obj = await asyncio.to_thread(_directory_request, '/resolve?code=' + code, None, 2.0)
            found = []
            for akey, pkey in (('address', 'port'), ('address6', 'port6')):
                if obj.get(akey) is None:
                    continue
                address, number = auto_address(obj.get(akey)), port(obj.get(pkey))
                if not valid_peer_address(address):
                    raise ValueError('directory address not allowed')
                if (address, number) not in found:
                    found.append((address, number))
            if not found:
                raise ValueError('directory returned no address')
            if os.environ.get('RTC_PREFER_IPV6') == '1':
                found.sort(key=lambda item: 0 if ':' in item[0] else 1)
            return found
        except Exception:
            return None

    async def relay_host_loop(self, tls_port):
        # Concurrent outbound registrations: one controller session opens several
        # independent TLS connections (control + HTTP/input/cursor attachments).
        relay_inst = getattr(self, '_relay_instance', None)
        if not relay_inst:
            import uuid as _uuid
            relay_inst = self._relay_instance = _uuid.uuid4().hex[:8]
        async def worker():
            host = self.cfg.listen[0]
            while not self.stopping:
                paired = False
                order = _relay_order()
                if order:
                    k = next(_relay_rr) % len(order)
                    order = order[k:] + order[:k]
                for rhost, rport in order:
                    ep = (rhost, rport)
                    rr = rw = lr = lw = None
                    try:
                        rr, rw = await asyncio.wait_for(asyncio.open_connection(rhost, rport), 1.5)
                        rw.write(('HOST %s %s%s\n' % (self.cfg.device_code, relay_inst,
                                                       _relay_auth_suffix('HOST', self.cfg.device_code))).encode('ascii'))
                        await rw.drain()
                        signal = await asyncio.wait_for(rr.readuntil(b'\n'), 300.0)
                        if signal.strip() != b'GO':
                            raise ConnectionError('relay did not link')
                        lr, lw = await asyncio.wait_for(asyncio.open_connection(host, tls_port), 2.0)
                        paired = True
                        _relay_mark(ep, True)
                        await _pipe_pair(rr, rw, lr, lw)
                        break
                    except Exception as exc:
                        _relay_mark(ep, False)
                        relay_log('host err %r' % (exc,))
                        with suppress(Exception):
                            if rw: rw.close()
                            if lw: lw.close()
                        continue
                await asyncio.sleep(0.2 if paired else 2.0)
        await asyncio.gather(*(worker() for _ in range(16)))

    async def start_relay_proxy(self, code, lease):
        async def handle(reader, writer):
            try:
                for rhost, rport in _relay_order():
                    ep = (rhost, rport)
                    rw = None
                    try:
                        rr, rw = await asyncio.wait_for(asyncio.open_connection(rhost, rport), 2.0)
                        rw.write(('CONNECT %s%s\n' % (code, _relay_auth_suffix('CONNECT', code))).encode('ascii'))
                        await rw.drain()
                        relay_log('proxy connected relay %s:%s' % (rhost, rport))
                        _relay_mark(ep, True)
                        await _pipe_pair(reader, writer, rr, rw)
                        return
                    except Exception as exc:
                        _relay_mark(ep, False)
                        relay_log('proxy err %r' % (exc,))
                        with suppress(Exception):
                            if rw: rw.close()
                        continue
            finally:
                with suppress(Exception):
                    writer.close()
        server = await asyncio.start_server(handle, self.cfg.listen[0], 0, backlog=16)
        lease.relay_server = server
        return server.sockets[0].getsockname()[1]

    async def resolve_and_dial(self, lease, pwd):
        code, pin = lease.request
        peer = getattr(lease, 'peer_address', None)
        candidates = []
        try:
            async with asyncio.timeout(TIMEOUT):
                if peer is not None:
                    address, number = await self.cfg.discovery.resolve(
                        code, listen_address=self.cfg.listen[0],
                        timeout=DISCOVERY_TIMEOUT, peer_address=peer)
                    address, number = auto_address(address), port(number)
                    if address != peer:
                        raise ConnectionError('discovery reply from unexpected peer')
                    candidates = [(address, number)]
                else:
                    try:
                        if os.environ.get('RTC_SKIP_DISCOVERY') == '1':
                            raise OSError('discovery skipped by test switch')
                        address, number = await self.cfg.discovery.resolve(
                            code, listen_address=self.cfg.listen[0],
                            timeout=DISCOVERY_TIMEOUT)
                        address, number = auto_address(address), port(number)
                        loop_a = address.startswith('127.') or address == '::1'
                        loop_l = self.cfg.listen[0].startswith('127.') or self.cfg.listen[0] == '::1'
                        if loop_a != loop_l:
                            raise ConnectionError('discovery address not in local scope')
                        candidates = [(address, number)]
                    except (OSError, ValueError, TypeError):
                        found = await self.directory_resolve(code)
                        if not found:
                            raise
                        candidates = found
        except (OSError, ValueError, TypeError):
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return
        if not self.active(lease):
            return
        lease.host_address = candidates[0][0]
        force = bool(os.environ.get('RTC_FORCE_RELAY')) or os.path.exists(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), 'relay.flag'))
        direct_endpoint = None
        if not force:
            for cand_address, cand_number in candidates:
                try:
                    async with asyncio.timeout(0.8):
                        dr, dw = await asyncio.open_connection(cand_address, cand_number)
                        dw.close()
                        with suppress(Exception):
                            await dw.wait_closed()
                    direct_endpoint = (cand_address, cand_number)
                    break
                except (OSError, asyncio.TimeoutError):
                    continue
        if direct_endpoint is None:
            try:
                proxy_port = await self.start_relay_proxy(code, lease)
                lease.relay_mode = True
                udp_viewer = UdpViewerRelay(code)
                try:
                    await udp_viewer.start()
                    lease.udp_viewer_relay = udp_viewer
                    lease.udp_endpoint = f'127.0.0.1:{udp_viewer.port}'
                except Exception as exc:
                    relay_log('udp viewer proxy failed: %r' % (exc,))
                    with suppress(Exception):
                        await udp_viewer.close()
                lease.sent = True
                await self.send_lease(lease, 'connect', address=self.cfg.listen[0], port=proxy_port, code=code, password=pwd, pin=pin or '')
                return
            except Exception:
                pass
        if direct_endpoint is None:
            direct_endpoint = candidates[0]
        lease.host_address = direct_endpoint[0]
        lease.sent = True
        await self.send_lease(lease, 'connect', address=direct_endpoint[0], port=direct_endpoint[1], code=code, password=pwd, pin=pin or '')
    def remote_metadata(self, msg):
        code, pin, name = (msg.get(k) for k in ('code', 'pin', 'name'))
        if (not valid_locator(code) or code == self.cfg.device_code or not valid_pin(pin) or
                pin == self.local_pin or not isinstance(name, str)):
            raise ValueError('invalid broker session identity')
        try:
            raw_name = device_name_bytes(name)
        except ValueError as exc:
            raise ValueError('invalid broker label') from exc
        return code, pin, raw_name

    async def start_host_engine(self, lease):
        try:
            if self.cfg.engine is None:
                lease.sources = self.cfg.channels
            else:
                want_token = udp_token_for(self.local_pin, lease.metadata[1])
                engine, sources = None, None
                idle = self.idle_engine
                if idle is not None:
                    self.cancel_idle_timer()
                    idle_sources = self.idle_sources
                    self.idle_engine = self.idle_sources = None
                    if idle.healthy() and getattr(idle, 'udp_token', '') == want_token:
                        engine, sources = idle, idle_sources
                    else:
                        with suppress(Exception):
                            await asyncio.to_thread(idle.close)
                if engine is None:
                    engine = self.cfg.engine()
                    engine.udp_port = UDP_PORT
                    engine.udp_token = want_token
                    async with asyncio.timeout(ENGINE_GRACE):
                        sources = await engine.start()
                lease.engine = engine
                lease.sources = sources
                udp_host = UdpRelayHost(self.cfg.device_code)
                try:
                    await udp_host.start()
                    lease.udp_relay_host = udp_host
                except Exception as exc:
                    relay_log('udp host proxy failed: %r' % (exc,))
                    with suppress(Exception):
                        await udp_host.close()
                token = udp_token_for(self.local_pin, lease.metadata[1])
                async def open_local(index):
                    source = lease.sources[index] if 0 <= index < len(lease.sources) else None
                    if not source:
                        raise ConnectionError('channel not available')
                    return await asyncio.open_connection(LOOPBACK, int(source))
                try:
                    lease.host_udp_tunnel = udp_tunnel.UdpTunnelHost(token, open_local, port=UDP_TUNNEL_PORT)
                    await lease.host_udp_tunnel.start()
                    tunnel_log('host listen %d ok' % UDP_TUNNEL_PORT)
                except OSError as exc:
                    lease.host_udp_tunnel = None
                    tunnel_log('host listen failed: %r' % (exc,))
        except (ValueError, OSError, RuntimeError, ExceptionGroup):
            await self.stop_lease(lease, 'ENGINE_START')
            return
        if not self.active(lease):
            return
        lease.phase = 'host_ready'
        await self.send_lease(lease, 'host_ready')
        while lease.engine is not None and self.active(lease):
            await asyncio.sleep(1)
            if not self.active(lease):
                return
            if not lease.engine.healthy():
                http, _, cursor = lease.sources
                lease.sources = http, None, cursor
                port = await lease.engine.recover_input() if lease.published else None
                if not self.active(lease):
                    return
                if port is None:
                    await self.stop_lease(lease, 'ENGINE_START')
                    return
                lease.sources = http, port, cursor

    async def local(self, rd, wr, lease, peer, index):
        if not lease.enter(index):
            return
        tunnel = None
        tunneled = False
        try:
            if getattr(lease, 'host_address', None):
                try:
                    if lease.udp_tunnel is None:
                        token = udp_token_for(self.local_pin, lease.metadata[1])
                        lease.udp_tunnel = udp_tunnel.UdpTunnelClient(
                            lease.host_address, UDP_TUNNEL_PORT, token)
                    ch = await lease.udp_tunnel.open_channel(index, rd, wr, timeout=1.5)
                    tunneled = True
                    tunnel_log('client channel %d open' % index)
                    await ch.closed.wait()
                except Exception as exc:
                    tunnel_log('client channel %d fallback: %r' % (index, exc))
            if not tunneled:
                tr, tunnel = await self.open_attachment(lease, peer, index)
                if index == INPUT_CHANNEL:
                    dscp(tunnel)
                await relay(rd, wr, tr, tunnel)
        except WIRE_ERRORS:
            pass
        finally:
            if tunnel:
                abort(tunnel)
            abort(wr)
            lease.children.pop(asyncio.current_task(), None)

    async def open_attachment(self, lease, peer, index):
        number = next(self.ids)
        writer = None
        try:
            async def announce(args):
                await self.send_lease(lease, 'attach', id=number, type=index, **args)
            reader, writer = await rendezvous(announce, lambda: self.active(lease) and lease.published, timeout=TIMEOUT)
            async with asyncio.timeout(TIMEOUT):
                await expect(reader, self.attached_marker)
            if not self.active(lease) or not lease.published or lease.pin != peer.pin:
                raise ConnectionError('session revoked')
            if index == CLIPBOARD:
                self.clipboard_streams[writer] = (lease, reader, peer.pin)
            return reader, writer
        except BaseException:
            if writer:
                abort(writer)
            raise


    async def bridge_offer(self, lease, number, index):
        writer = None
        try:
            async def announce(args):
                await self.send_lease(lease, 'bridge', id=number, **args)
            reader, writer = await rendezvous(announce, lambda: self.active(lease) and lease.published, timeout=TIMEOUT)
            if not self.active(lease) or not lease.published:
                raise ConnectionError('session revoked')
            if index == CLIPBOARD:
                self.clipboard_streams[writer] = (lease, reader, lease.pin)
            # The token here is process-local only. Go already verified the
            # fresh TLS attachment against the exact admitted lease and slot.
            await self.attach(reader, writer, lease.pin, lease.token, index)
        except WIRE_ERRORS:
            if self.active(lease):
                await self.send_lease(lease, 'refuse', id=number)
        finally:
            lease.children.pop(asyncio.current_task(), None)
            if writer:
                self.clipboard_streams.pop(writer, None)
                abort(writer)

    async def exchange_clipboard(self, lease, reader, writer, pin):
        def authorized():
            return self.active(lease) and lease.published and lease.pin == pin

        claimed = self.clipboard_streams.get(writer)
        if (not claimed or claimed[0] is not lease or claimed[1] is not reader or claimed[2] != pin or
                not authorized()):
            raise ConnectionError('clipboard does not belong to the authenticated broker stream')
        # The single-use handoff never comes from the loopback peer itself.
        del self.clipboard_streams[writer]
        await self.cfg.broker_clipboard(reader, writer, authorized=authorized, images=True)

    async def stage_metadata(self, lease, msg):
        try:
            code, pin, name = self.remote_metadata(msg)
        except ValueError:
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return False
        try:
            bound = self.state.expected(code)
        except STORE_ERRORS:
            await self.stop_lease(lease, 'TRUST_STORE')
            return False
        if bound not in (None, pin) or (not lease.incoming and
                (code != lease.request[0] or lease.request[1] not in (None, pin))):
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return False
        lease.metadata = (code, pin, name)
        lease.pin = bytes.fromhex(pin)
        lease.prompt = None
        return True

    async def prepare_view(self, lease):
        peer = SimpleNamespace(pin=lease.pin)
        async def parked(reader, writer, index):
            await lease.opened.wait()
            if self.active(lease):
                await self.local(reader, writer, lease, peer, index)

        def accept(reader, writer, index):
            if not self.active(lease) or len(lease.children) >= sum(lease.limits):
                abort(writer)
                return
            task = self.spawn(parked(reader, writer, index))
            lease.children[task] = -1
            def cleanup(t):
                # This is also the owner when canceled before the first task step.
                lease.children.pop(t, None)
                abort(writer)
            task.add_done_callback(cleanup)

        try:
            for index in range(len(CHANNELS)):
                server = await asyncio.start_server(lambda r, w, i=index: accept(r, w, i), LOOPBACK, 0, backlog=16)
                lease.listeners.append(server)
        except OSError:
            await self.stop_lease(lease, 'VIEW_START')
            return
        lease.local_ports = tuple(s.sockets[0].getsockname()[1] for s in lease.listeners)
        lease.phase = 'view_staged'
        code, _, name = lease.metadata
        udp = _view_udp_endpoint(lease)
        self.event('VIEW_PREPARE', lease.generation, *lease.local_ports, *device_metadata(code, lease.pin, name), *([udp] if udp else []))

    async def commit(self, lease, msg):
        try:
            same = lease.metadata == self.remote_metadata(msg)
        except ValueError:
            same = False
        if not same:
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return
        if lease.engine is not None and not lease.engine.healthy():
            await self.stop_lease(lease, 'ENGINE_START')
            return
        code, pin, _ = lease.metadata
        try:
            bound = self.state.expected(code)
        except STORE_ERRORS:
            await self.stop_lease(lease, 'TRUST_STORE')
            return
        if bound not in (None, pin):
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return
        lease.phase = 'commit_ready'
        await self.send_lease(lease, 'activate')

    async def publish(self, lease):
        code, pin, name = lease.metadata
        # Only the final broker receipt, not either local prepare/activate,
        # may publish a new trust binding. A local failure closes this lease.
        try:
            bound = self.state.bind_success(code, pin)
        except STORE_ERRORS:
            await self.stop_lease(lease, 'TRUST_STORE')
            return
        if not bound:
            await self.stop_lease(lease, 'NOT_ADMITTED')
            return
        lease.published = True
        metadata = device_metadata(code, lease.pin, name)
        if lease.incoming:
            lease.token = bytes(32)  # process-local; Go proves the LAN attachment
            self.event('HOST', lease.generation, *metadata)
            return
        udp = _view_udp_endpoint(lease)
        self.event('VIEW', lease.generation, *lease.local_ports, *metadata, *([udp] if udp else []))
        lease.opened.set()
        peer = SimpleNamespace(pin=lease.pin)
        for enabled, stream in ((self.cfg.clipboard, self.outgoing_clipboard),
                                (self.cfg.audio and self.cfg.audio.control, self.outgoing_audio),
                                (self.cfg.drop and self.cfg.drop.mailbox, self.outgoing_drop)):
            if enabled:
                task = self.spawn(stream(lease, peer))
                lease.children[task] = -1
                task.add_done_callback(lambda t: lease.children.pop(t, None))

    async def receipt(self, msg):
        kind = msg['event']
        if kind in ('registration', 'password_applied', 'password_failed') or (kind == 'error' and msg.get('op') == 'register'):
            await self.password_receipt(msg)
            return
        g = msg.get('generation')
        if not event_id(g) or kind not in ('closed', 'busy', 'denied', 'prompt', 'host_pending', 'view_pending',
                                           'host_commit', 'view_commit', 'host', 'view', 'offer', 'attach_failed'):
            raise ConnectionError('unexpected broker receipt')
        lease = self.lease
        if lease is None or lease.generation != g:
            if g % 2 and g > self.inbound and (kind == 'host_pending' or kind == 'prompt' and msg.get('role') == 'host'):
                self.inbound = g
                # Never let an incoming handshake displace an outgoing discovery.
                if lease is not None:
                    await self.broker.send('end', generation=g)
                    return
                lease = self.new_lease(incoming=True, generation=g)
            else:
                return
        if kind == 'closed':
            await self.settle(lease)
            return
        if not self.active(lease):
            return
        if kind in ('denied', 'busy') and not lease.incoming and not lease.published:
            self.event('ERROR', g, 'BUSY' if kind == 'busy' else 'NOT_ADMITTED')
        elif kind == 'prompt':
            serial, code = msg.get('id'), msg.get('comparison')
            if (not event_id(serial) or not comparison(code) or msg.get('role') != ('host' if lease.incoming else 'view')
                    or lease.phase != 'pending'):
                raise ConnectionError('invalid approval receipt')
            lease.prompt, lease.phase = serial, 'prompt'
            self.event('REQUEST' if lease.incoming else 'VERIFY', g, code, serial)
        elif kind in ('host_pending', 'view_pending') and lease.phase in ('pending', 'prompt'):
            if (kind == 'host_pending') != lease.incoming:
                raise ConnectionError('invalid prepare direction')
            if await self.stage_metadata(lease, msg):
                if lease.incoming:
                    lease.phase = 'host_staged'
                    self.event('HOST_PREPARE', g)
                else:
                    await self.prepare_view(lease)
        elif kind == ('host_commit' if lease.incoming else 'view_commit') and lease.phase == ('host_ready' if lease.incoming else 'view_ready'):
            await self.commit(lease, msg)
        elif kind == ('host' if lease.incoming else 'view') and lease.phase == 'commit_ready' and not lease.published:
            if lease.metadata != self.remote_metadata(msg):
                raise ConnectionError('changed committed identity')
            await self.publish(lease)
        elif kind == 'offer':
            number, index = msg.get('id'), msg.get('type')
            if not event_id(number) or type(index) is not int:
                raise ConnectionError('invalid attachment receipt')
            if (not lease.incoming or not lease.published or index not in self.enabled_channels or
                    len(lease.children) >= sum(lease.limits)):
                await self.send_lease(lease, 'refuse', id=number)
                return
            task = self.spawn(self.bridge_offer(lease, number, index))
            lease.children[task] = -1
            task.add_done_callback(lambda t: lease.children.pop(t, None))
        elif kind == 'attach_failed' and event_id(msg.get('id')):
            pass
        else:
            raise ConnectionError('invalid broker transition')

    async def run(self):
        controller_only = os.environ.get('RTC_CONTROLLER_ONLY') == '1'
        details = self.cfg.numeric
        self.local_pin = details.pin
        try:
            self.state = NumericState(details.cert.parent, self.local_pin)
        except STORE_ERRORS:
            raise ConnectionError('numeric identity storage unavailable') from None
        self.broker = await BrokerPipe.start(details.broker)
        self.failure = asyncio.get_running_loop().create_future()
        discovery = incoming = ui = directory_task = relay_task = None
        try:
            async with asyncio.timeout(TIMEOUT):
                sid = operator(allow_system=True)
                try:
                    with private_handle(details.cert, sid, read=True), private_handle(details.key, sid, read=True):
                        start_fields = dict(address=self.cfg.listen[0], port=(0 if controller_only else self.cfg.listen[1]),
                                            code=self.cfg.device_code, cert=str(details.cert), key=str(details.key),
                                            pin=self.local_pin, budget=str(self.state.budget_path),
                                            name=self.device_name.decode('utf-8'), channels=sorted(self.enabled_channels))
                        if getattr(self.cfg, 'listen6', None):
                            start_fields['address6'] = self.cfg.listen6
                        await self.broker.send('start', **start_fields)
                        ready = await self.broker.receive()
                except (ValueError, pywintypes.error):
                    raise ConnectionError('broker identity storage unavailable') from None
                if ready['event'] != 'ready' or ready.get('pin') != self.local_pin:
                    raise ConnectionError('broker did not confirm device identity')
                if not controller_only:
                    discovery = await self.cfg.discovery.start(code=self.cfg.device_code, address=self.cfg.listen[0], remote=True,
                                                              port=port(ready.get('port')))
            broker_port = port(ready.get('port'))
            broker_port6 = ready.get('port6') if getattr(self.cfg, 'listen6', None) else None
            if broker_port6 is not None:
                try:
                    broker_port6 = port(broker_port6)
                except ValueError:
                    broker_port6 = None
            if not controller_only:
                directory_task = asyncio.create_task(self.directory_loop(broker_port, broker_port6))
                relay_task = asyncio.create_task(self.relay_host_loop(broker_port))
                if os.environ.get('RTC_NAT_MAP', '1') != '0':
                    def _natmap_bg():
                        try:
                            import nat_map
                            res = nat_map.ensure_mapping([('udp', UDP_PORT), ('udp', UDP_TUNNEL_PORT)], timeout=2.0)
                            relay_log('nat map %r' % (res,))
                        except Exception as exc:
                            relay_log('nat map err %r' % (exc,))
                    threading.Thread(target=_natmap_bg, daemon=True).start()
            queue = asyncio.Queue(maxsize=1)
            threading.Thread(target=read_commands, args=(asyncio.get_running_loop(), queue), daemon=True).start()
            self.event('READY', self.local_pin)
            incoming = asyncio.create_task(self.broker.receive())
            ui = asyncio.create_task(queue.get())
            while True:
                done, _ = await asyncio.wait((ui, incoming, self.failure), return_when=asyncio.FIRST_COMPLETED)
                if self.failure in done:
                    raise self.failure.result()
                # A queued operator cancellation takes precedence over commit.
                if ui in done:
                    words = ui.result()
                    if words is None or words == ['QUIT']:
                        break
                    await self.command(words)
                    ui = asyncio.create_task(queue.get())
                if incoming in done:
                    await self.receipt(incoming.result())
                    incoming = asyncio.create_task(self.broker.receive())
        finally:
            self.stopping = True
            for task in (incoming, ui, directory_task, relay_task):
                if task is not None:
                    task.cancel()
            await asyncio.gather(*(task for task in (incoming, ui, directory_task, relay_task) if task is not None), return_exceptions=True)
            if discovery is not None:
                with suppress(OSError):
                    discovery.close()
            if self.lease is not None:
                self.lease.revoke()
            try:
                await self.broker.close()
            finally:
                await self.settle(self.lease)
                await self.close_idle_engine()
