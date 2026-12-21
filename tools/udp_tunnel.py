"""Authenticated reliable UDP tunnel for the LAN trial's control/input/cursor streams.

TCP/TLS through the broker is kept for signalling and authentication.  After the lease is
authorised, the three local loopback channels (HTTP control, input, cursor) are carried over
one direct UDP socket, like UU keeps its realtime traffic on UDP and TCP only for setup.

Wire format: 20-byte little-endian header + payload.
  b'RTCU' | type:u8 | channel:u8 | seq:u32 | ack:u32 | flags:u32 | length:u16
Per channel each direction has its own packet sequence; ACK is the next expected sequence
(cumulative).  Data is split into <=1200-byte packets, a sliding window of 64 packets is
retransmitted after RTO, and out-of-order packets are buffered.  LAN-only for now: the
payload is authenticated by the session token but not encrypted.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import os
import socket
import struct
import time
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b'RTCU'
AUTH, OPEN, OPEN_ACK, DATA, ACK, FIN, AUTH_OK, PING, CLOSE = range(1, 10)
HINIT, HRESP, HCONF = 10, 11, 12
FLAG_ENC = 0x80000000
HDR = struct.Struct('<4sBBIIIH')
FRAG = 1200
WINDOW = 64
RTO = 0.12
MAX_TRIES = 40


def pack_packet(typ, ch, seq=0, ack=0, payload=b'', flags=0):
    return HDR.pack(MAGIC, typ, ch, seq, ack, flags, len(payload)) + payload


def _dual_stack_socket(port):
    """IPv6 UDP socket that also handles IPv4 peers as ::ffff:a.b.c.d."""
    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(('::', int(port)))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def _peer_sockaddr(host, port):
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
    for info in socket.getaddrinfo(host, port, socket.AF_INET6, socket.SOCK_DGRAM, 0, socket.AI_V4MAPPED):
        sa = info[4]
        return (sa[0], port, sa[2] if len(sa) > 2 else 0, sa[3] if len(sa) > 3 else 0)
    raise OSError('cannot resolve UDP tunnel peer')


def _addr_key(addr):
    ip = ipaddress.ip_address(addr[0])
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip).lower(), int(addr[1])


def _psk(token):
    raw = token.decode('ascii', 'ignore') if isinstance(token, bytes) else str(token)
    if len(raw) % 2 == 0 and raw and all(c in '0123456789abcdefABCDEF' for c in raw):
        return bytes.fromhex(raw)
    return raw.encode('ascii')


def _hkdf32(ikm, salt, info):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b'\x01', hashlib.sha256).digest()[:32]


def _pub_raw(priv):
    n = priv.public_key().public_numbers()
    return n.x.to_bytes(32, 'big') + n.y.to_bytes(32, 'big')


def _client_pub_obj(cpub):
    return ec.EllipticCurvePublicNumbers(
        int.from_bytes(cpub[:32], 'big'), int.from_bytes(cpub[32:], 'big'),
        ec.SECP256R1()).public_key()


class _Channel:
    def __init__(self, endpoint, ch, reader, writer):
        self.ep = endpoint
        self.ch = ch
        self.reader = reader
        self.writer = writer
        self.out_q = asyncio.Queue()
        self.next_seq = 0
        self.unacked = {}          # seq -> [type, payload, sent_at]
        self.in_expected = 0
        self.in_buf = {}
        self.eof_req = False
        self.fin_sent = False
        self.remote_eof = False
        self.in_q = asyncio.Queue()
        self.opened = asyncio.Event()
        self.closed = asyncio.Event()
        self.tasks = []
        self._closing = False
        self.cwnd = 32.0
        self.ssthresh = 64.0
        self.rto = RTO
        self.srtt = 0.0
        self.rttvar = 0.0
        self.max_cwnd = 256.0

    def pump(self):
        limit = max(1, min(WINDOW, int(self.cwnd)))
        while len(self.unacked) < limit:
            try:
                payload = self.out_q.get_nowait()
            except asyncio.QueueEmpty:
                break
            seq = self.next_seq
            self.next_seq += 1
            self.unacked[seq] = [DATA, payload, time.monotonic(), False]
            self.ep.send_pkt(DATA, self.ch, seq, payload=payload)
        if self.eof_req and self.out_q.empty() and not self.fin_sent:
            seq = self.next_seq
            self.next_seq += 1
            self.unacked[seq] = [FIN, b'', time.monotonic(), False]
            self.fin_sent = True
            self.ep.send_pkt(FIN, self.ch, seq)

    def send_ack(self):
        self.ep.send_pkt(ACK, self.ch, ack=self.in_expected)

    def on_packet(self, typ, seq, ack, payload):
        if typ == ACK:
            self.on_ack(ack)
            return
        if typ == CLOSE:
            asyncio.create_task(self.close())
            return
        # DATA / FIN
        if seq < self.in_expected:
            self.send_ack()
            return
        if seq == self.in_expected:
            self._deliver(typ, payload)
            self.in_expected += 1
            while self.in_expected in self.in_buf:
                t, p = self.in_buf.pop(self.in_expected)
                self._deliver(t, p)
                self.in_expected += 1
            self.send_ack()
        elif seq > self.in_expected and seq < self.in_expected + 4096:
            self.in_buf.setdefault(seq, (typ, payload))
            self.send_ack()

    def _deliver(self, typ, payload):
        if typ == DATA:
            if payload:
                self.in_q.put_nowait(payload)
        elif typ == FIN:
            self.remote_eof = True
            self.in_q.put_nowait(None)

    def on_ack(self, ack):
        now = time.monotonic()
        acked = 0
        for seq in [s for s in self.unacked if s < ack]:
            typ, payload, sent, retried = self.unacked.pop(seq)
            acked += 1
            if not retried:
                sample = now - sent
                if self.srtt == 0.0:
                    self.srtt = sample
                    self.rttvar = sample / 2.0
                else:
                    self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - sample)
                    self.srtt = 0.875 * self.srtt + 0.125 * sample
                self.rto = min(1.0, max(0.04, self.srtt + max(0.02, 4.0 * self.rttvar)))
        if acked:
            if self.cwnd < self.ssthresh:
                self.cwnd = min(self.max_cwnd, self.cwnd + acked)
            else:
                self.cwnd = min(self.max_cwnd, self.cwnd + max(1.0, acked / max(1.0, self.cwnd)))
        self.pump()

    def retransmit(self, now):
        if self._closing:
            return
        timeout = False
        for seq, ent in list(self.unacked.items()):
            if now - ent[2] > self.rto:
                ent[2] = now
                ent[3] = True
                timeout = True
                self.ep.send_pkt(ent[0], self.ch, seq, payload=ent[1])
        if timeout:
            # one multiplicative decrease per timeout round (Reno-style AIMD)
            self.ssthresh = max(8.0, self.cwnd / 2.0)
            self.cwnd = max(8.0, self.cwnd / 2.0)
            self.rto = min(1.0, max(0.06, self.rto * 1.5))

    def start(self):
        self.tasks = [asyncio.create_task(self._reader_loop()),
                      asyncio.create_task(self._writer_loop())]
        self.tasks.append(asyncio.create_task(self._supervise()))

    async def _reader_loop(self):
        try:
            while True:
                data = await self.reader.read(16384)
                if not data:
                    break
                for off in range(0, len(data), FRAG):
                    self.out_q.put_nowait(data[off:off + FRAG])
                self.pump()
            self.eof_req = True
            self.pump()
        except (OSError, ConnectionError, asyncio.CancelledError):
            pass

    async def _writer_loop(self):
        try:
            while True:
                item = await self.in_q.get()
                if item is None:
                    break
                self.writer.write(item)
                await asyncio.wait_for(self.writer.drain(), 10)
            with_close = getattr(self.writer, 'write_eof', None)
            if with_close:
                try:
                    with_close()
                except OSError:
                    pass
            try:
                self.writer.close()
            except OSError:
                pass
        except (OSError, ConnectionError, asyncio.TimeoutError, asyncio.CancelledError):
            pass

    async def _supervise(self):
        try:
            await asyncio.gather(*self.tasks[:2], return_exceptions=True)
        finally:
            await self.close()

    async def close(self):
        if self._closing:
            return
        self._closing = True
        for t in self.tasks:
            if t is not asyncio.current_task() and not t.done():
                t.cancel()
        try:
            self.writer.close()
        except Exception:
            pass
        self.ep.channels.pop(self.ch, None)
        self.closed.set()


class _Endpoint(asyncio.DatagramProtocol):
    def __init__(self, role, token, open_cb=None, peer=None):
        self.role = role
        self.token = token
        self.psk = _psk(token)
        self.secure = bool(self.psk)
        self.open_cb = open_cb
        self.peer = peer
        self.transport = None
        self.authorized = False
        self.channels = {}
        self.pending = set()
        self._timer = None
        self._closed = False
        self.session_key = None
        self.aes = None
        self.hs_pending = None
        self.hs_reply = None

    def start_auth(self):
        if not self.secure or self.role != 'client' or self.hs_pending is not None:
            return
        priv = ec.generate_private_key(ec.SECP256R1())
        cpub = _pub_raw(priv)
        nc = os.urandom(16)
        self.hs_pending = (priv, cpub, nc)
        self.send_pkt(HINIT, payload=cpub + nc, raw=True)

    def resend_auth(self):
        if self.role == 'client' and self.hs_pending is not None:
            priv, cpub, nc = self.hs_pending
            self.send_pkt(HINIT, payload=cpub + nc, raw=True)

    def _client_hresp(self, payload):
        if self.role != 'client' or self.hs_pending is None or len(payload) < 112:
            return
        priv, cpub, nc = self.hs_pending
        hpub, ns, mac = payload[:64], payload[64:80], payload[80:112]
        tr = b'rtc-tunnel-hs-v1|' + cpub + hpub + nc + ns
        expect = hmac.new(self.psk, tr, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expect):
            return
        try:
            z = priv.exchange(ec.ECDH(), _client_pub_obj(hpub))
        except Exception:
            return
        key = _hkdf32(z, nc + ns, b'rtc-tunnel-v1')
        confirm = hmac.new(self.psk, b'rtc-tunnel-confirm-v1|' + tr + mac, hashlib.sha256).digest()
        self.session_key = key
        self.aes = AESGCM(key)
        self.authorized = True
        self.hs_pending = None
        self.send_pkt(HCONF, payload=confirm, raw=True)

    def _host_hinit(self, payload, addr):
        if self.role != 'host' or len(payload) < 80:
            return
        cpub, nc = payload[:64], payload[64:80]
        if (self.hs_pending is not None and _addr_key(self.hs_pending.get('addr')) == _addr_key(addr) and
                self.hs_pending.get('cpub') == cpub and self.hs_pending.get('nc') == nc):
            self.send_pkt(HRESP, payload=self.hs_reply, raw=True, to=addr)
            return
        try:
            priv = ec.generate_private_key(ec.SECP256R1())
            hpub = _pub_raw(priv)
            ns = os.urandom(16)
            z = priv.exchange(ec.ECDH(), _client_pub_obj(cpub))
        except Exception:
            return
        tr = b'rtc-tunnel-hs-v1|' + cpub + hpub + nc + ns
        mac = hmac.new(self.psk, tr, hashlib.sha256).digest()
        key = _hkdf32(z, nc + ns, b'rtc-tunnel-v1')
        reply = hpub + ns + mac
        self.hs_pending = {'addr': addr, 'cpub': cpub, 'nc': nc, 'tr': tr, 'mac': mac, 'key': key}
        self.hs_reply = reply
        self.send_pkt(HRESP, payload=reply, raw=True, to=addr)

    def _host_hconf(self, payload, addr):
        if (self.role != 'host' or self.hs_pending is None
                or _addr_key(self.hs_pending.get('addr')) != _addr_key(addr)):
            return
        tr, mac = self.hs_pending['tr'], self.hs_pending['mac']
        expect = hmac.new(self.psk, b'rtc-tunnel-confirm-v1|' + tr + mac, hashlib.sha256).digest()
        if not hmac.compare_digest(payload, expect):
            return
        if self.peer is not None and _addr_key(self.peer) != _addr_key(addr):
            self._drop_all()
        self.peer = addr
        self.session_key = self.hs_pending['key']
        self.aes = AESGCM(self.session_key)
        self.authorized = True
        self.hs_pending = None
        self.send_pkt(AUTH_OK)

    def connection_made(self, transport):
        self.transport = transport
        self._timer = asyncio.create_task(self._retransmit_loop())

    def connection_lost(self, exc):
        self._closed = True
        if self._timer:
            self._timer.cancel()
        for c in list(self.channels.values()):
            asyncio.create_task(c.close())

    def send_pkt(self, typ, ch=0, seq=0, ack=0, payload=b'', raw=False, to=None):
        target = to or self.peer
        if self.transport is None or target is None or self._closed:
            return
        try:
            if not raw and self.session_key is not None and self.aes is not None and typ != HCONF:
                flags = FLAG_ENC
                ln = len(payload) + 16
                head = HDR.pack(MAGIC, typ & 0xFF, ch & 0xFF, seq & 0xFFFFFFFF, ack & 0xFFFFFFFF, flags, ln)
                dirb = 1 if self.role == 'host' else 0
                nonce = bytes([dirb, typ & 0xFF, ch & 0xFF, 0]) + struct.pack('<II', seq & 0xFFFFFFFF, ack & 0xFFFFFFFF)
                data = head + self.aes.encrypt(nonce, payload, head)
            else:
                data = pack_packet(typ, ch, seq, ack, payload)
            self.transport.sendto(data, target)
        except (OSError, ValueError):
            pass

    def _drop_all(self):
        for c in list(self.channels.values()):
            asyncio.create_task(c.close())
        self.channels.clear()
        self.pending.clear()

    def datagram_received(self, data, addr):
        if len(data) < HDR.size:
            return
        magic, typ, ch, seq, ack, flags, ln = HDR.unpack_from(data, 0)
        if magic != MAGIC or HDR.size + ln != len(data):
            return
        payload = data[HDR.size:]
        if self.secure:
            if typ == HINIT and self.role == 'host':
                self._host_hinit(payload, addr); return
            if typ == HRESP and self.role == 'client':
                self._client_hresp(payload); return
            if typ == HCONF and self.role == 'host':
                self._host_hconf(payload, addr); return
            if flags & FLAG_ENC:
                if self.session_key is None or self.aes is None or (self.role == 'host' and _addr_key(addr) != _addr_key(self.peer)):
                    return
                try:
                    head = data[:HDR.size]
                    dirb = 0 if self.role == 'host' else 1
                    nonce = bytes([dirb, typ & 0xFF, ch & 0xFF, 0]) + struct.pack('<II', seq, ack)
                    payload = self.aes.decrypt(nonce, payload, head)
                except Exception:
                    return
            else:
                # Legacy plaintext packets are refused once the secure tunnel is in use.
                if typ in (HINIT, HRESP, HCONF):
                    return
                return
            if self.role == 'host' and (not self.authorized or _addr_key(addr) != _addr_key(self.peer)):
                return
            if self.role == 'client' and not self.authorized:
                return
        else:
            if self.role == 'host':
                if typ == AUTH:
                    if payload == self.token:
                        if self.peer is not None and _addr_key(self.peer) != _addr_key(addr):
                            self._drop_all()
                        self.peer = addr
                        self.authorized = True
                        self.send_pkt(AUTH_OK, 0)
                    return
                if not self.authorized or _addr_key(addr) != _addr_key(self.peer):
                    return
            else:
                if typ == AUTH_OK:
                    return
        if typ == AUTH_OK:
            return
        if typ == OPEN:
            if self.role == 'host':
                if ch not in self.channels and ch not in self.pending:
                    self.pending.add(ch)
                    asyncio.create_task(self._host_open(ch))
            else:
                c = self.channels.get(ch)
                if c:
                    c.opened.set()
            return
        if typ == OPEN_ACK:
            if self.role == 'client':
                c = self.channels.get(ch)
                if c:
                    c.opened.set()
            return
        c = self.channels.get(ch)
        if c is not None and typ in (DATA, ACK, FIN, CLOSE):
            c.on_packet(typ, seq, ack, payload)

    async def _host_open(self, ch):
        try:
            reader, writer = await self.open_cb(ch)
        except Exception:
            self.pending.discard(ch)
            return
        self.pending.discard(ch)
        if self._closed or ch in self.channels or not self.authorized:
            try:
                writer.close()
            except Exception:
                pass
            return
        c = _Channel(self, ch, reader, writer)
        self.channels[ch] = c
        self.send_pkt(OPEN_ACK, ch)
        c.start()

    async def _retransmit_loop(self):
        try:
            while not self._closed:
                await asyncio.sleep(0.04)
                now = time.monotonic()
                for c in list(self.channels.values()):
                    c.retransmit(now)
        except asyncio.CancelledError:
            pass

    async def shutdown(self):
        self._closed = True
        if self._timer:
            self._timer.cancel()
        for c in list(self.channels.values()):
            await c.close()
        if self.transport is not None:
            self.transport.close()


class UdpTunnelClient:
    def __init__(self, host, port, token):
        self.host = host
        self.port = int(port)
        self.token = token.encode('ascii') if isinstance(token, str) else token
        self.endpoint = None
        self.transport = None
        self.lock = asyncio.Lock()

    async def start(self):
        async with self.lock:
            if self.transport is not None:
                return
            loop = asyncio.get_running_loop()
            peer = _peer_sockaddr(self.host, self.port)
            self.endpoint = _Endpoint('client', self.token, peer=peer)
            self.transport, _ = await loop.create_datagram_endpoint(
                lambda: self.endpoint, sock=_dual_stack_socket(0))

    async def open_channel(self, ch, reader, writer, timeout=1.5):
        await self.start()
        c = _Channel(self.endpoint, ch, reader, writer)
        self.endpoint.channels[ch] = c
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        opened = False
        while loop.time() < deadline:
            if self.endpoint.secure:
                if not self.endpoint.authorized:
                    if self.endpoint.hs_pending is None:
                        self.endpoint.start_auth()
                    else:
                        self.endpoint.resend_auth()
                    await asyncio.sleep(0.02)
                    continue
                self.endpoint.send_pkt(OPEN, ch)
            else:
                self.endpoint.send_pkt(AUTH, 0, payload=self.token)
                self.endpoint.send_pkt(OPEN, ch)
            try:
                await asyncio.wait_for(c.opened.wait(), 0.05)
                opened = True
                break
            except asyncio.TimeoutError:
                pass
        if not opened:
            try:
                self.endpoint.send_pkt(CLOSE, ch)
            except Exception:
                pass
            # Do not close the local TCP viewer connection: the caller falls back to
            # the broker tunnel with these same reader/writer streams still intact.
            c._closing = True
            c.closed.set()
            self.endpoint.channels.pop(ch, None)
            raise TimeoutError('udp tunnel open timeout')
        c.start()
        return c

    async def close(self):
        if self.endpoint is not None:
            await self.endpoint.shutdown()
            self.endpoint = None
            self.transport = None


class UdpTunnelHost:
    def __init__(self, token, open_cb, port=8862):
        self.token = token.encode('ascii') if isinstance(token, str) else token
        self.open_cb = open_cb
        self.port = int(port)
        self.endpoint = None
        self.transport = None

    async def start(self):
        loop = asyncio.get_running_loop()
        self.endpoint = _Endpoint('host', self.token, open_cb=self.open_cb)
        self.transport, _ = await loop.create_datagram_endpoint(
            lambda: self.endpoint, sock=_dual_stack_socket(self.port))

    async def close(self):
        if self.endpoint is not None:
            await self.endpoint.shutdown()
            self.endpoint = None
            self.transport = None
