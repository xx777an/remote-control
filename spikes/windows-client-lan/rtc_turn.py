#!/usr/bin/env python3
"""Minimal standard TURN (RFC 5766 / RFC 5389 subset, UDP) for Hermes RTC.

Supports Binding, Allocate (UDP), Refresh, CreatePermission, ChannelBind,
Send/Data indications and ChannelData with long-term credential auth.
Intended as a compatibility relay alongside the app-native RTCU/UDP relay.
"""
import argparse
import asyncio
import hashlib
import hmac
import os
import re
import secrets
import socket
import struct
import time

MAGIC = 0x2112A442
COOKIE = struct.pack('!I', MAGIC)
ATTR_MAPPED = 0x0001
ATTR_USERNAME = 0x0006
ATTR_MI = 0x0008
ATTR_ERROR = 0x0009
ATTR_CHANNEL = 0x000C
ATTR_LIFETIME = 0x000D
ATTR_XOR_PEER = 0x0012
ATTR_DATA = 0x0013
ATTR_REALM = 0x0014
ATTR_NONCE = 0x0015
ATTR_XOR_RELAY = 0x0016
ATTR_REQ_TRANSPORT = 0x0019
ATTR_XOR_MAPPED = 0x0020
ATTR_SOFTWARE = 0x8022


def msg_type(method, cls):
    return ((method & 0x0F80) << 2) | ((method & 0x0070) << 1) | (method & 0x000F) | ((cls & 3) << 4)


def parse_type(t):
    method = (t & 0x000F) | ((t & 0x00E0) >> 1) | ((t & 0x3E00) >> 2)
    cls = (t >> 4) & 3
    return method, cls


def parse_attrs(data):
    attrs = []
    i = 20
    while i + 4 <= len(data):
        atype, alen = struct.unpack('!HH', data[i:i + 4])
        val = data[i + 4:i + 4 + alen]
        attrs.append((atype, val, i))
        i += 4 + ((alen + 3) & ~3)
    return attrs


def attr(atype, val):
    return struct.pack('!HH', atype, len(val)) + val + b'\x00' * ((-len(val)) % 4)


def xor_addr(ip, port, txid=b''):
    tx = (txid + b'\x00' * 12)[:12]
    if ':' in ip:
        mask = COOKIE + tx
        raw = socket.inet_pton(socket.AF_INET6, ip)
        return bytes([0, 2]) + struct.pack('!H', port ^ (MAGIC >> 16)) + bytes(
            a ^ b for a, b in zip(raw, mask))
    return bytes([0, 1]) + struct.pack('!H', port ^ (MAGIC >> 16)) + bytes(
        a ^ b for a, b in zip(socket.inet_aton(ip), COOKIE))


def parse_xor_addr(val, txid):
    if len(val) < 8:
        return None
    port = struct.unpack('!H', val[2:4])[0] ^ (MAGIC >> 16)
    if val[1] == 2:
        if len(val) < 20:
            return None
        tx = (txid + b'\x00' * 12)[:12]
        mask = COOKIE + tx
        raw = bytes(a ^ b for a, b in zip(val[4:20], mask))
        return socket.inet_ntop(socket.AF_INET6, raw), port
    if val[1] != 1:
        return None
    raw = bytes(a ^ b for a, b in zip(val[4:8], COOKIE))
    return socket.inet_ntoa(raw), port


def error_code(code, phrase):
    return struct.pack('!HBB', 0, code // 100, code % 100) + phrase.encode('ascii')


def build(txid, mtype, attrs, key=None):
    body = b''.join(attrs)
    hdr_len = len(body)
    if key is not None:
        hdr_len += 24
    head = struct.pack('!HHI', mtype, hdr_len, MAGIC) + txid
    msg = head + body
    if key is not None:
        mac = hmac.new(key, msg, hashlib.sha1).digest()
        msg += attr(ATTR_MI, mac)
    return msg


def verify_mi(raw, key):
    if len(raw) < 20:
        return False
    attrs = parse_attrs(raw)
    mi = next(((v, off) for t, v, off in attrs if t == ATTR_MI), None)
    if mi is None:
        return False
    val, off = mi
    head = bytearray(raw[:20])
    struct.pack_into('!H', head, 2, off - 20 + 24)
    expect = hmac.new(key, bytes(head) + raw[20:off], hashlib.sha1).digest()
    return hmac.compare_digest(expect, val)


def load_users(path):
    users = {}
    if path and os.path.exists(path):
        for line in open(path, 'r', encoding='utf-8'):
            line = line.strip()
            if not line or line.startswith('#') or ':' not in line:
                continue
            u, p = line.split(':', 1)
            users[u] = p
    return users


def resolve_public_ip(host='hs.xjann.cn', dns_server='223.5.5.5', timeout=3.0):
    """Get current public IPv4: HTTP echo first (DDNS may lag behind PPPoE), then DNS."""
    import urllib.request
    orig_gai = socket.getaddrinfo
    def _v4_gai(host, port, family=0, *args, **kwargs):
        return orig_gai(host, port, socket.AF_INET, *args, **kwargs)
    socket.getaddrinfo = _v4_gai
    try:
        for url in ('http://ifconfig.me/ip', 'http://api.ipify.org', 'https://api.ipify.org'):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'curl/8'})
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                ip = op.open(req, timeout=timeout).read().decode('ascii', 'ignore').strip().splitlines()[0].strip()
                if re.fullmatch(r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}', ip):
                    return ip
            except Exception:
                pass
    finally:
        socket.getaddrinfo = orig_gai
    try:
        qname = b''.join(bytes([len(part)]) + part.encode('ascii') for part in host.rstrip('.').split('.')) + b'\x00'
        qid = secrets.token_bytes(2)
        pkt = qid + b'\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00' + qname + b'\x00\x01\x00\x01'
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        s.sendto(pkt, (dns_server, 53))
        data, _ = s.recvfrom(1024)
        s.close()
        if len(data) < 12 or data[0:2] != qid:
            return None
        ancount = struct.unpack('!H', data[6:8])[0]
        i = 12
        while i < len(data) and data[i] != 0:
            i += 1 + data[i]
        i += 5  # zero label + qtype + qclass
        for _ in range(ancount):
            if i >= len(data):
                break
            if data[i] & 0xC0 == 0xC0:
                i += 2
            else:
                while i < len(data) and data[i] != 0:
                    i += 1 + data[i]
                i += 1
            if i + 10 > len(data):
                break
            rtype, rclass, ttl, rdlen = struct.unpack('!HHIH', data[i:i + 10])
            i += 10
            if rtype == 1 and rdlen == 4:
                return socket.inet_ntoa(data[i:i + 4])
            i += rdlen
    except Exception:
        return None
    return None


class Allocation:
    def __init__(self, server, client_key, transport, now):
        self.server = server
        self.client_addr = client_key
        self.transport = transport
        self.expires = now + 600.0
        self.permissions = {}   # ip -> expires
        self.channels = {}      # channel -> (ip, port, expires)
        self.relay_port = None
        self.key = None


class TcpSession:
    def __init__(self, server, reader, writer):
        self.server = server
        self.reader = reader
        self.writer = writer
        peer = writer.get_extra_info('peername')
        self.peer = (peer[0], peer[1]) if peer else ('0.0.0.0', 0)
        self.closed = False

    def send(self, data):
        if self.closed or self.writer.is_closing():
            return
        try:
            self.writer.write(data)
        except Exception:
            self.closed = True

    async def run(self):
        try:
            while True:
                head = await self.reader.readexactly(4)
                if head[0] & 0xC0 == 0x40:
                    ch, ln = struct.unpack('!HH', head[:4])
                    body = await self.reader.readexactly(ln) if ln else b''
                    self.server.handle_message(head + body, self)
                else:
                    total = 20 + struct.unpack('!H', head[2:4])[0]
                    body = await self.reader.readexactly(total - 4) if total > 4 else b''
                    self.server.handle_message(head + body, self)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            self.closed = True
            self.server.drop_client(self)
            try:
                self.writer.close()
            except Exception:
                pass


class TurnServer(asyncio.DatagramProtocol):
    def __init__(self, users, realm='hermes', external_ip='127.0.0.1', port_min=0, port_max=0):
        self.users = users
        self.port_min = port_min
        self.port_max = port_max
        self._port_next = port_min
        self.realm = realm
        self.external_ip = external_ip
        self.transport = None
        self.allocs = {}
        self.nonces = {}
        self.loop = None

    def connection_made(self, transport):
        self.transport = transport
        self.loop = asyncio.get_running_loop()

    def mapped_addr(self, target):
        if isinstance(target, TcpSession):
            return target.peer
        return target

    def send_raw(self, target, data):
        if isinstance(target, TcpSession):
            target.send(data)
        else:
            try:
                sock = self.transport.get_extra_info('socket')
                if sock is not None and sock.family == socket.AF_INET6 and len(target) == 2:
                    target = (target[0], target[1], 0, 0)
            except Exception:
                pass
            self.transport.sendto(data, target)

    def drop_client(self, target):
        alloc = self.allocs.pop(target, None)
        if alloc:
            try:
                alloc.transport.close()
            except Exception:
                pass

    def tcp_session(self, reader, writer):
        session = TcpSession(self, reader, writer)
        asyncio.create_task(session.run())

    def datagram_received(self, data, addr):
        self.handle_message(data, addr[:2] if len(addr) > 2 else addr)

    def handle_message(self, data, target):
        try:
            if len(data) < 4:
                return
            if data[0] & 0xC0 == 0x40:
                ch, ln = struct.unpack('!HH', data[:4])
                payload = data[4:4 + ln]
                alloc = self.allocs.get(target)
                if alloc and ch in alloc.channels:
                    ip, port, exp = alloc.channels[ch]
                    if exp > time.monotonic():
                        alloc.transport.sendto(payload, (ip, port))
                return
            if len(data) < 20:
                return
            mtype, mlen, magic = struct.unpack('!HHI', data[:8])
            if magic != MAGIC:
                return
            txid = data[8:20]
            raw = data[:20 + mlen] if 20 + mlen <= len(data) else data
            attrs = parse_attrs(raw)
            amap = {t: v for t, v, _ in attrs}
            method, cls = parse_type(mtype)
            mapped = self.mapped_addr(target)
            if method == 1 and cls == 0:
                self.send(target, txid, msg_type(1, 1), [attr(ATTR_XOR_MAPPED, xor_addr(*mapped, txid=txid))])
                return
            if method == 6 and cls == 1:
                alloc = self.allocs.get(target)
                if not alloc:
                    return
                peer = parse_xor_addr(amap.get(ATTR_XOR_PEER, b''), txid)
                payload = amap.get(ATTR_DATA, b'')
                if peer and self.permitted(alloc, peer[0]):
                    alloc.transport.sendto(payload, peer)
                return
            if cls != 0:
                return
            if not self.check_auth(raw, attrs, amap, target, txid, method):
                return
            key = self.key_for(amap)
            now = time.monotonic()
            if method == 0x03:  # Allocate
                alloc = self.allocs.get(target)
                if alloc is None:
                    if amap.get(ATTR_REQ_TRANSPORT, b'\x11')[0] != 17:
                        self.err(target, txid, method, 442, 'Unsupported Transport Protocol', key=key)
                        return
                    async def create():
                        proto = PeerProtocol(self, target)
                        attempts = 1
                        if self.port_min and self.port_max:
                            attempts = self.port_max - self.port_min + 1
                        last_exc = None
                        for _ in range(attempts):
                            if self.port_min and self.port_max:
                                want = self._port_next
                                self._port_next += 1
                                if self._port_next > self.port_max:
                                    self._port_next = self.port_min
                            else:
                                want = 0
                            try:
                                tr, _ = await self.loop.create_datagram_endpoint(
                                    lambda: proto, local_addr=('0.0.0.0', want))
                                break
                            except OSError as exc:
                                last_exc = exc
                                tr = None
                        if tr is None:
                            raise last_exc or OSError('no relay port available')
                        alloc = Allocation(self, target, tr, now)
                        alloc.key = key
                        sock = tr.get_extra_info('socket')
                        if sock is not None:
                            alloc.relay_port = sock.getsockname()[1]
                        return alloc
                    fut = asyncio.ensure_future(create())
                    fut.add_done_callback(lambda f: self.finish_allocate(f, target, txid, method, key))
                    return
                alloc.expires = now + 600.0
                alloc.key = key
                self.send_allocate_success(target, txid, alloc, key)
                return
            if method == 0x04:  # Refresh
                alloc = self.allocs.get(target)
                if alloc:
                    alloc.expires = now + 600.0
                    self.send(target, txid, msg_type(4, 1), [attr(ATTR_LIFETIME, struct.pack('!I', 600))],
                              key=key)
                else:
                    self.err(target, txid, method, 437, 'Allocation Mismatch', key=key)
                return
            if method == 0x08:  # CreatePermission
                alloc = self.allocs.get(target)
                if not alloc:
                    self.err(target, txid, method, 437, 'Allocation Mismatch', key=key)
                    return
                for t, v, _ in attrs:
                    if t == ATTR_XOR_PEER:
                        peer = parse_xor_addr(v, txid)
                        if peer:
                            alloc.permissions[peer[0]] = now + 300.0
                self.send(target, txid, msg_type(8, 1), [], key=key)
                return
            if method == 0x09:  # ChannelBind
                alloc = self.allocs.get(target)
                if not alloc:
                    self.err(target, txid, method, 437, 'Allocation Mismatch', key=key)
                    return
                ch = struct.unpack('!H', amap[ATTR_CHANNEL][:2])[0] if ATTR_CHANNEL in amap else None
                peer = parse_xor_addr(amap.get(ATTR_XOR_PEER, b''), txid)
                if ch is None or not peer:
                    self.err(target, txid, method, 400, 'Bad Request', key=key)
                    return
                alloc.permissions[peer[0]] = now + 300.0
                alloc.channels[ch] = (peer[0], peer[1], now + 600.0)
                self.send(target, txid, msg_type(9, 1), [], key=key)
                return
            self.err(target, txid, method, 420, 'Unknown Attribute', key=key)
        except Exception:
            pass

    def key_for(self, amap):
        user = amap.get(ATTR_USERNAME, b'').decode('ascii', 'ignore')
        pwd = self.users.get(user)
        if pwd is None:
            return None
        return hashlib.md5(('%s:%s:%s' % (user, self.realm, pwd)).encode('utf-8')).digest()

    def check_auth(self, raw, attrs, amap, target, txid, method):
        user = amap.get(ATTR_USERNAME, b'').decode('ascii', 'ignore')
        nonce = amap.get(ATTR_NONCE, b'').decode('ascii', 'ignore')
        realm = amap.get(ATTR_REALM, b'').decode('ascii', 'ignore')
        need = (not user or not nonce or realm != self.realm or ATTR_MI not in amap or
                nonce not in self.nonces or self.nonces[nonce] < time.time() or user not in self.users)
        if need:
            new_nonce = secrets.token_hex(16)
            self.nonces[new_nonce] = time.time() + 600.0
            at = [attr(ATTR_REALM, self.realm.encode()), attr(ATTR_NONCE, new_nonce.encode()),
                  attr(ATTR_ERROR, error_code(401, 'Unauthorized'))]
            self.send(target, txid, msg_type(method, 3), at)
            return False
        key = self.key_for(amap)
        if key is None or not verify_mi(raw, key):
            new_nonce = secrets.token_hex(16)
            self.nonces[new_nonce] = time.time() + 600.0
            at = [attr(ATTR_REALM, self.realm.encode()), attr(ATTR_NONCE, new_nonce.encode()),
                  attr(ATTR_ERROR, error_code(401, 'Unauthorized'))]
            self.send(target, txid, msg_type(method, 3), at)
            return False
        return True

    def permitted(self, alloc, ip):
        exp = alloc.permissions.get(ip, 0)
        return exp > time.monotonic()

    def send(self, target, txid, mtype, attrs, key=None):
        self.send_raw(target, build(txid, mtype, attrs, key=key))

    def err(self, target, txid, method, code, phrase, key=None):
        self.send(target, txid, msg_type(method, 3),
                  [attr(ATTR_ERROR, error_code(code, phrase))], key=key)

    def send_allocate_success(self, target, txid, alloc, key=None):
        mapped = self.mapped_addr(target)
        attrs = [attr(ATTR_XOR_RELAY, xor_addr(self.external_ip, alloc.relay_port, txid)),
                 attr(ATTR_XOR_MAPPED, xor_addr(*mapped, txid=txid)),
                 attr(ATTR_LIFETIME, struct.pack('!I', 600))]
        self.send(target, txid, msg_type(3, 1), attrs, key=key)

    def finish_allocate(self, fut, target, txid, method, key):
        try:
            alloc = fut.result()
        except Exception:
            self.err(target, txid, method, 508, 'Insufficient Capacity', key=key)
            return
        if isinstance(target, TcpSession) and target.closed:
            try:
                alloc.transport.close()
            except Exception:
                pass
            return
        self.allocs[target] = alloc
        self.send_allocate_success(target, txid, alloc, key)

    async def cleanup(self):
        while True:
            now = time.monotonic()
            for target, alloc in list(self.allocs.items()):
                if alloc.expires <= now:
                    self.allocs.pop(target, None)
                    try:
                        alloc.transport.close()
                    except Exception:
                        pass
            for n, exp in list(self.nonces.items()):
                if exp < time.time():
                    self.nonces.pop(n, None)
            await asyncio.sleep(5.0)


class PeerProtocol(asyncio.DatagramProtocol):
    def __init__(self, server, client_key):
        self.server = server
        self.client_addr = client_key

    def datagram_received(self, data, addr):
        alloc = self.server.allocs.get(self.client_addr)
        if not alloc or not self.server.permitted(alloc, addr[0]):
            return
        now = time.monotonic()
        for ch, (ip, port, exp) in alloc.channels.items():
            if ip == addr[0] and port == addr[1] and exp > now:
                frame = struct.pack('!HH', ch, len(data)) + data
                self.server.send_raw(self.client_addr, frame)
                return
        txid = secrets.token_bytes(12)
        attrs = [attr(ATTR_XOR_PEER, xor_addr(*addr)), attr(ATTR_DATA, data)]
        self.server.send(self.client_addr, txid, msg_type(7, 1), attrs, key=alloc.key)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=3479)
    ap.add_argument('--realm', default='hermes')
    ap.add_argument('--external-ip', default='127.0.0.1')
    ap.add_argument('--users-file', default='')
    ap.add_argument('--relay-port-min', type=int, default=0)
    ap.add_argument('--relay-port-max', type=int, default=0)
    ap.add_argument('--relay-port6-min', type=int, default=0)
    ap.add_argument('--relay-port6-max', type=int, default=0)
    ap.add_argument('--tcp-port', type=int, default=0)
    ap.add_argument('--tls-port', type=int, default=5349)
    ap.add_argument('--tls-cert', default='')
    ap.add_argument('--tls-key', default='')
    args = ap.parse_args()
    uf = args.users_file or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'turn-auth.txt')
    users = load_users(uf)
    if not users:
        raise SystemExit('no TURN users configured in %s' % uf)
    async def run():
        loop = asyncio.get_running_loop()
        ext_ip = args.external_ip
        if ext_ip == 'auto':
            ext_ip = resolve_public_ip() or '127.0.0.1'
            print('turn external-ip auto -> %s' % ext_ip, flush=True)
        server = TurnServer(users, realm=args.realm, external_ip=ext_ip,
                            port_min=args.relay_port_min, port_max=args.relay_port_max)
        tr, _ = await loop.create_datagram_endpoint(lambda: server, local_addr=(args.host, args.port))
        tcp_server = None
        tls_server = None
        tcp_port = args.tcp_port or args.port
        if tcp_port:
            tcp_server = await asyncio.start_server(lambda r, w: server.tcp_session(r, w), args.host, tcp_port)
            print('turn listen tcp %s:%d' % (args.host, tcp_port), flush=True)
        if args.tls_port and args.tls_cert and args.tls_key:
            import ssl
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(args.tls_cert, args.tls_key)
            tls_server = await asyncio.start_server(lambda r, w: server.tcp_session(r, w), args.host, args.tls_port, ssl=ctx)
            print('turn listen tls %s:%d' % (args.host, args.tls_port), flush=True)
        print('turn listen udp %s:%d realm=%s users=%d ext=%s' % (args.host, args.port, args.realm, len(users), ext_ip), flush=True)
        # IPv6 dual-stack control listeners (IPv4 relayed transport; v6only sockets avoid conflicting with v4 binds)
        import socket as _sk
        def v6sock(stype, port):
            so = _sk.socket(_sk.AF_INET6, stype)
            so.setsockopt(_sk.IPPROTO_IPV6, _sk.IPV6_V6ONLY, 1)
            so.setsockopt(_sk.SOL_SOCKET, _sk.SO_REUSEADDR, 1)
            so.bind(('::', port))
            so.setblocking(False)
            return so
        server6 = TurnServer(users, realm=args.realm, external_ip=ext_ip,
                             port_min=args.relay_port6_min or (args.relay_port_min + 100 if args.relay_port_min else 0),
                             port_max=args.relay_port6_max or (args.relay_port_max + 100 if args.relay_port_max else 0))
        try:
            tr6, _ = await loop.create_datagram_endpoint(lambda: server6, sock=v6sock(_sk.SOCK_DGRAM, args.port))
            print('turn listen udp6 [::]:%d relay_ports=%d-%d' % (args.port, server6.port_min, server6.port_max), flush=True)
        except OSError as exc:
            tr6 = None
            print('turn ipv6 udp unavailable: %r' % (exc,), flush=True)
        if tcp_port:
            try:
                tcp6 = await asyncio.start_server(lambda r, w: server6.tcp_session(r, w), sock=v6sock(_sk.SOCK_STREAM, tcp_port))
                print('turn listen tcp6 [::]:%d' % tcp_port, flush=True)
            except OSError as exc:
                print('turn ipv6 tcp unavailable: %r' % (exc,), flush=True)
        if args.tls_port and args.tls_cert and args.tls_key:
            try:
                tls6 = await asyncio.start_server(lambda r, w: server6.tcp_session(r, w), sock=v6sock(_sk.SOCK_STREAM, args.tls_port), ssl=ctx)
                print('turn listen tls6 [::]:%d' % args.tls_port, flush=True)
            except OSError as exc:
                print('turn ipv6 tls unavailable: %r' % (exc,), flush=True)
        async def refresh_ext():
            while args.external_ip == 'auto':
                await asyncio.sleep(60.0)
                ip = await asyncio.to_thread(resolve_public_ip)
                if ip and ip != server.external_ip:
                    server.external_ip = ip
                    server6.external_ip = ip
                    print('turn external-ip refreshed -> %s' % ip, flush=True)
        task = asyncio.create_task(server.cleanup())
        ext_task = asyncio.create_task(refresh_ext())
        try:
            await asyncio.Future()
        finally:
            task.cancel(); tr.close()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
