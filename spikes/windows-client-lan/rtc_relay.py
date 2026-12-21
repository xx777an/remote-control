"""Minimal outbound-friendly TCP rendezvous relay for RTC.

Host agents keep one outbound TCP connection to this server (HOST <code>).
A controller opens CONNECT <code>; the two byte streams are paired and the
existing end-to-end TLS session runs through the relay unchanged.  The relay
never sees plaintext control data.  Small-scale public deployment uses N305.
"""
import argparse, asyncio, hashlib, hmac, ipaddress, json, os, re, socket, struct, time

CODE_RE = re.compile(r'^[0-9]{9}$')
AUTH_SKEW = 300.0


def load_secret(path=None):
    paths = []
    if path:
        paths.append(path)
    env = os.environ.get('RTC_RELAY_AUTH_FILE')
    if env:
        paths.append(env)
    paths.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'relay-auth.txt'))
    for p in paths:
        try:
            data = open(p, 'rb').read().strip()
            if data:
                return data
        except OSError:
            continue
    return None


def tcp_mac(secret, role, code, ts):
    return hmac.new(secret, ('%s:%s:%s' % (role, code, ts)).encode('ascii'), hashlib.sha256).hexdigest()[:32]


def udp_mac(secret, kind, code_bytes, ts):
    return hmac.new(secret, b'U:' + kind + b':' + code_bytes + b':' + str(ts).encode('ascii'),
                    hashlib.sha256).digest()[:16]


def log(msg):
    try:
        import os
        folder = os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'), 'HermesRtc')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'relay.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


async def pipe(reader, writer, done):
    try:
        writer.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        for t in done:
            if not t.done():
                t.cancel()


UDP_MAGIC = b'RTCU'
UDP_AUTH_MAGIC = b'RTCV'
STUN_COOKIE = b'\x21\x12\xa4\x42'


def _norm_addr(addr):
    """Canonical (ip, port) for a v4/v6 or IPv4-mapped dual-stack socket address."""
    ip = ipaddress.ip_address(addr[0])
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip), int(addr[1])


def _endpoint_packet(kind_code, addr):
    """Endpoint announcement: legacy 'P' for IPv4, extended 'Q' for IPv6."""
    ip, port = _norm_addr(addr)
    packed = ipaddress.ip_address(ip).packed
    tag = b'P' if len(packed) == 4 else b'Q'
    return UDP_MAGIC + tag + kind_code + packed + struct.pack('!H', port)


def stun_binding_response(data, addr):
    """RFC 5389 Binding Success (XOR-MAPPED-ADDRESS) so standard STUN probes work too."""
    if len(data) < 20 or data[:2] != b'\x00\x01' or data[4:8] != STUN_COOKIE:
        return None
    xport = addr[1] ^ 0x2112
    ip, _ = _norm_addr(addr)
    packed = ipaddress.ip_address(ip).packed
    if len(packed) == 4:
        xip = bytes(a ^ b for a, b in zip(packed, STUN_COOKIE))
        attr = b'\x00\x20\x00\x08\x00\x01' + struct.pack('!H', xport) + xip
    else:
        mask = STUN_COOKIE + data[8:20]
        xip = bytes(a ^ b for a, b in zip(packed, mask))
        attr = b'\x00\x20\x00\x14\x00\x02' + struct.pack('!H', xport) + xip
    return b'\x01\x01' + struct.pack('!H', len(attr)) + STUN_COOKIE + data[8:20] + attr


def _dual_stack_socket(kind, port, host='0.0.0.0'):
    """Dual-stack socket when bound to a wildcard, otherwise the requested family."""
    sock = socket.socket(socket.AF_INET6, kind)
    try:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.bind(('::' if host in ('0.0.0.0', '::', '') else host, int(port)))
        return sock
    except BaseException:
        sock.close()
        raise


def mobile_binding(secret, ip, port, nonce):
    data = b'MB45' + nonce + socket.inet_aton(ip) + struct.pack('!HI',port,int(time.time()))
    return data+hmac.digest(secret,data,'sha256')[:16]


class UdpRelay(asyncio.DatagramProtocol):
    """Best-effort UDP TURN relay for video.

    Host backend registers with H + 9-digit code; controller sends C + code + payload.
    Both sides are outbound, so it works through NAT without an inbound port on either PC.
    Video/control payloads stay end-to-end encrypted; the relay only forwards bytes.
    """
    HOST_TTL = 120.0
    CTRL_TTL = 30.0
    MAX_CODES = 5000
    MAX_DATAGRAM = 8192

    def __init__(self, rate_pps=20000.0, rate_burst=40000.0, secret=None, quota_bytes=0):
        self.secret = secret
        self.quota_bytes = int(quota_bytes or 0)
        self.bytes_by_code = {}
        self.quota_dropped = 0
        self.auth_fail = 0
        self.transport = None
        self.hosts = {}        # code -> (addr, mono)
        self.controllers = {}  # code -> (addr, mono)
        self.host_codes = {}   # host addr -> code
        self.p2p_sent = {}     # code -> (host addr, controller addr, mono)
        self.rate_pps = float(rate_pps)
        self.rate_burst = float(rate_burst)
        self.buckets = {}      # ip -> [tokens, mono]
        self.last_cleanup = time.monotonic()
        self.dropped = 0

    def _allow(self, ip, now):
        if self.rate_pps <= 0:
            return True
        b = self.buckets.get(ip)
        if b is None:
            if len(self.buckets) > 8192:
                self.buckets.clear()
            self.buckets[ip] = [self.rate_burst - 1.0, now]
            return self.rate_burst >= 1.0
        tokens = min(self.rate_burst, b[0] + (now - b[1]) * self.rate_pps)
        b[1] = now
        if tokens < 1.0:
            b[0] = tokens
            return False
        b[0] = tokens - 1.0
        return True

    def _cleanup(self, now):
        for code in [c for c, v in self.hosts.items() if now - v[1] > self.HOST_TTL]:
            addr, _ = self.hosts.pop(code)
            key = _norm_addr(addr)
            if self.host_codes.get(key) == code:
                self.host_codes.pop(key, None)
            self.p2p_sent.pop(code, None)
        for code in [c for c, v in self.controllers.items() if now - v[1] > self.CTRL_TTL]:
            self.controllers.pop(code, None)
            self.p2p_sent.pop(code, None)
        for code in [c for c, v in self.p2p_sent.items() if now - v[2] > 30.0]:
            self.p2p_sent.pop(code, None)
        self.last_cleanup = now

    def connection_made(self, transport):
        self.transport = transport
        try:
            sock = transport.get_extra_info('socket')
            if sock is not None:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 << 20)
        except (AttributeError, OSError):
            pass

    @staticmethod
    def _endpoint_bytes(addr):
        return socket.inet_aton(addr[0]) + struct.pack('!H', addr[1])

    def datagram_received(self, data, addr):
        if len(data) > self.MAX_DATAGRAM:
            self.dropped += 1
            return
        now = time.monotonic()
        if now - self.last_cleanup >= 5.0:
            self._cleanup(now)
        if not self._allow(_norm_addr(addr)[0], now):
            self.dropped += 1
            return
        if data[:4] == b'MB45' and len(data) == 42 and self.secret:
            ip, port = _norm_addr(addr)
            if ':' not in ip:
                try: self.transport.sendto(mobile_binding(self.secret,ip,port,data[4:16]),addr)
                except OSError: pass
            return
        # Standard STUN Binding Request.
        resp = stun_binding_response(data, addr)
        if resp is not None:
            try:
                self.transport.sendto(resp, addr)
            except OSError:
                pass
            return
        # Minimal STUN-like binding service: returns the sender's observed UDP endpoint.
        if data[:4] == b'RTCS':
            try:
                ip, port = _norm_addr(addr)
                packed = ipaddress.ip_address(ip).packed
                reply = (b'RTCS' + socket.inet_aton(ip) if len(packed) == 4 else b'RTCS6' + packed)
                self.transport.sendto(reply + struct.pack('!H', port), addr)
            except OSError:
                pass
            return
        payload = b''
        if data[:4] == UDP_AUTH_MAGIC:
            if not self.secret or len(data) < 34:
                self.auth_fail += 1
                return
            kind = data[4:5]
            raw_code = data[5:14]
            if not raw_code.isdigit():
                return
            ts = struct.unpack('!I', data[14:18])[0]
            mac = data[18:34]
            if abs(time.time() - ts) > AUTH_SKEW or not hmac.compare_digest(
                    mac, udp_mac(self.secret, kind, raw_code, ts)):
                self.auth_fail += 1
                return
            payload = data[34:]
            code = raw_code.decode('ascii')
        elif len(data) >= 14 and data[:4] == UDP_MAGIC:
            if self.secret:
                self.auth_fail += 1
                return
            kind = data[4:5]
            raw_code = data[5:14]
            if not raw_code.isdigit():
                return
            code = raw_code.decode('ascii')
            payload = data[14:]
        else:
            code = self.host_codes.get(_norm_addr(addr))
            if code:
                cent = self.controllers.get(code)
                if cent and now - cent[1] <= self.CTRL_TTL:
                    tot = self.bytes_by_code.get(code, 0) + len(data)
                    if self.quota_bytes and tot > self.quota_bytes:
                        self.quota_dropped += 1
                        return
                    self.bytes_by_code[code] = tot
                    self.transport.sendto(data, cent[0])
            return
        if kind == b'H':
            old = self.hosts.get(code)
            if (old is not None and _norm_addr(old[0]) != _norm_addr(addr)
                    and self.host_codes.get(_norm_addr(old[0])) == code):
                self.host_codes.pop(_norm_addr(old[0]), None)
            if old is None and len(self.hosts) >= self.MAX_CODES:
                victim = min(self.hosts.items(), key=lambda kv: kv[1][1])[0]
                vaddr, _ = self.hosts.pop(victim)
                if self.host_codes.get(_norm_addr(vaddr)) == victim:
                    self.host_codes.pop(_norm_addr(vaddr), None)
            self.hosts[code] = (addr, now)
            self.host_codes[_norm_addr(addr)] = code
            return
        if kind == b'C':
            if code not in self.controllers and len(self.controllers) >= self.MAX_CODES:
                victim = min(self.controllers.items(), key=lambda kv: kv[1][1])[0]
                self.controllers.pop(victim, None)
            self.controllers[code] = (addr, now)
            ent = self.hosts.get(code)
            if ent and now - ent[1] <= 60.0:
                host_addr = ent[0]
                # Tell both sides the other's public/observed UDP endpoint so they
                # can try direct P2P hole punching while still relaying this packet.
                last = self.p2p_sent.get(code)
                if (last is None or _norm_addr(last[0]) != _norm_addr(host_addr)
                        or _norm_addr(last[1]) != _norm_addr(addr) or now - last[2] >= 2.0):
                    try:
                        self.transport.sendto(_endpoint_packet(raw_code, host_addr), addr)
                        self.transport.sendto(_endpoint_packet(raw_code, addr), host_addr)
                        self.p2p_sent[code] = (host_addr, addr, now)
                    except OSError:
                        pass
                if payload:
                    tot = self.bytes_by_code.get(code, 0) + len(payload)
                    if self.quota_bytes and tot > self.quota_bytes:
                        self.quota_dropped += 1
                        return
                    self.bytes_by_code[code] = tot
                    self.transport.sendto(payload, host_addr)
            return


class Relay:
    def __init__(self, secret=None):
        self.secret = secret
        self.idle_hosts = {}   # code -> [(reader, writer), ...]
        self.host_instance = {}  # code -> instance id of live host backend
        self.ip_active = {}
        self.auth_fail = 0
        self.pairs_active = 0
        self.mobile = {}
        self.seen = {}
        self.mobile_active = 0
        self.mobile_dials = {}

    def accept_mobile(self, role, code, ticket):
        if not self.secret or not re.fullmatch(r'[0-9]{10}\.[0-9a-f]{24}\.[0-9a-f]{64}',ticket):
            return False
        now = time.time()
        tag, mac = ticket.rsplit('.', 1)
        if abs(now-int(tag[:10])) > 45 or ticket in self.seen:
            return False
        msg = ('rtc-mobile-1:%s:%s:%s' % (role, code, tag)).encode('ascii')
        if not hmac.compare_digest(hmac.digest(self.secret,msg,'sha256').hex(), mac):
            return False
        if len(self.seen) >= 256:
            self.seen = {k:v for k,v in self.seen.items() if v>now}
            if len(self.seen) >= 8192: return False
        self.seen[ticket] = now+95
        return True

    async def mobile_pair(self, role, code, reader, writer):
        # An isolated reverse socket pool. Never dial a client-supplied address.
        if role == 'MHOST':
            pool = self.mobile.setdefault(code, [])
            if len(pool)>=12: return
            done = asyncio.Event()
            item = (reader, writer, done)
            pool.append(item)
            try:
                try: await asyncio.wait_for(done.wait(), 50)
                except asyncio.TimeoutError:
                    if item not in pool: await done.wait()
            finally:
                if item in pool: pool.remove(item)
                if not pool and self.mobile.get(code) is pool: self.mobile.pop(code,None)
            return
        now = time.monotonic()
        recent = [t for t in self.mobile_dials.get(code,()) if t>now-60]
        if len(recent)>=90 or self.mobile_active>=64: return
        if len(self.mobile_dials)>256:
            self.mobile_dials={k:v for k,v in self.mobile_dials.items() if v and v[-1]>now-60}
        self.mobile_dials[code]=recent+[now]
        for _ in range(25):
            slots = self.mobile.get(code)
            while slots:
                hr, hw, done = slots.pop()
                if not hr.at_eof() and not hw.is_closing(): break
                done.set()
            else:
                await asyncio.sleep(.08); continue
            break
        else: return
        self.mobile_active += 1
        tasks = []
        try:
            hw.write(b'GO\n'); await hw.drain()
            writer.write(b'OK\n'); await writer.drain()
            tasks = [asyncio.create_task(pipe(reader,hw,[])),asyncio.create_task(pipe(hr,writer,[]))]
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.mobile_active -= 1
            for t in tasks: t.cancel()
            done.set()
            await asyncio.gather(*tasks,return_exceptions=True)

    async def handle(self, reader, writer):
        peer = writer.get_extra_info('peername')
        ip = peer[0] if peer else '?'
        if self.ip_active.get(ip, 0) >= 96:
            try: writer.close()
            except Exception: pass
            return
        self.ip_active[ip] = self.ip_active.get(ip, 0) + 1
        try:
            line = await asyncio.wait_for(reader.readuntil(b'\n'), 5.0)
            if len(line) > 160:
                writer.close(); return
            parts = line.decode('ascii', 'ignore').strip().split()
            if len(parts) < 2 or not CODE_RE.fullmatch(parts[1]):
                writer.close(); return
            role, code = parts[0], parts[1]
            if role in ('MHOST','MDIAL'):
                if len(parts)==3 and self.accept_mobile(role,code,parts[2]):
                    await self.mobile_pair(role,code,reader,writer)
                else:
                    self.auth_fail+=1
                return
            if role not in ('HOST', 'CONNECT'):
                writer.close(); return
            if self.secret:
                min_len = 5 if role == 'HOST' else 4
                if len(parts) != min_len or not parts[-2].isdigit():
                    self.auth_fail += 1
                    writer.close(); return
                ts = int(parts[-2])
                if abs(time.time() - ts) > AUTH_SKEW or not hmac.compare_digest(parts[-1], tcp_mac(self.secret, role, code, ts)):
                    self.auth_fail += 1
                    log('auth reject %s %s' % (role, code))
                    writer.close(); return
                parts = parts[:-2]
            elif role == 'HOST' and len(parts) > 3 or role == 'CONNECT' and len(parts) != 2:
                writer.close(); return
            if role == 'HOST':
                inst = parts[2] if len(parts) > 2 else ''
                if inst and self.host_instance.get(code) != inst:
                    for old_reader, old_writer in self.idle_hosts.pop(code, []):
                        try: old_writer.close()
                        except Exception: pass
                    self.host_instance[code] = inst
                lst = self.idle_hosts.setdefault(code, [])
                lst.append((reader, writer))
                if len(lst) > 32:
                    old = lst.pop(0)
                    try: old[1].close()
                    except Exception: pass
                log('host %s from %s' % (code, peer[0] if peer else '?'))
                try:
                    await writer.wait_closed()
                except (OSError, ConnectionError):
                    pass
                lst = self.idle_hosts.get(code)
                if lst:
                    try: lst.remove((reader, writer))
                    except ValueError: pass
                    if not lst:
                        self.idle_hosts.pop(code, None)
            elif role == 'CONNECT':
                host = None
                for _ in range(100):
                    lst = self.idle_hosts.get(code)
                    if lst:
                        while lst:
                            host = lst.pop()  # newest registration first
                            if not lst:
                                self.idle_hosts.pop(code, None)
                            if not host[1].is_closing():
                                break
                            host = None
                        if host is not None:
                            break
                    await asyncio.sleep(0.1)
                if host is None:
                    log('connect %s miss' % code)
                    writer.close(); return
                hreader, hwriter = host
                self.pairs_active += 1
                log('pair %s controller=%s host=%s' % (code, peer[0] if peer else '?',
                                                       hwriter.get_extra_info('peername')[0]))
                try:
                    hwriter.write(b'GO\n')
                    await hwriter.drain()
                except OSError:
                    writer.close(); return
                tasks = [
                    asyncio.create_task(pipe(reader, hwriter, [])),
                    asyncio.create_task(pipe(hreader, writer, [])),
                ]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    for w in (hwriter, writer):
                        try: w.close()
                        except Exception: pass
                    self.pairs_active = max(0, self.pairs_active - 1)
                    log('done %s' % code)
            else:
                writer.close()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            n = self.ip_active.get(ip, 1) - 1
            if n <= 0:
                self.ip_active.pop(ip, None)
            else:
                self.ip_active[ip] = n
            try:
                writer.close()
            except Exception:
                pass


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=9083)
    ap.add_argument('--udp-rate', type=float, default=20000.0, help='per-IP UDP packets/sec (0 disables)')
    ap.add_argument('--udp-burst', type=float, default=40000.0)
    ap.add_argument('--auth-file', default='')
    ap.add_argument('--quota-mb', type=float, default=0.0, help='per-device-code relay quota in MB (0 unlimited)')
    ap.add_argument('--stats-file', default='')
    args = ap.parse_args()
    secret = load_secret(args.auth_file or None)
    relay = Relay(secret=secret)
    if args.host in ('0.0.0.0', '::', ''):
        tcp_sock = _dual_stack_socket(socket.SOCK_STREAM, args.port)
        tcp_sock.listen(512)
        server = await asyncio.start_server(relay.handle, sock=tcp_sock)
    else:
        server = await asyncio.start_server(relay.handle, args.host, args.port)
    loop = asyncio.get_running_loop()
    udp_holder = []
    def make_udp():
        proto = UdpRelay(rate_pps=args.udp_rate, rate_burst=args.udp_burst, secret=secret,
                         quota_bytes=int(args.quota_mb * 1024 * 1024))
        globals()['_stats_udp_ref'] = proto
        return proto
    udp_sock = _dual_stack_socket(socket.SOCK_DGRAM, args.port, args.host)
    udp_transport, _ = await loop.create_datagram_endpoint(make_udp, sock=udp_sock)
    udp_holder.append(None)
    stats_path = args.stats_file or os.path.join(
        os.environ.get('ProgramData', r'C:\ProgramData'), 'HermesRtc', 'relay-stats.json')
    async def stats_loop():
        while True:
            try:
                sock = udp_transport.get_extra_info('socket')
                udp = getattr(sock, '_rtc_udp_relay', None)
                data = {
                    'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'auth': bool(secret),
                    'quota_mb': args.quota_mb,
                    'tcp': {'mobile_active':relay.mobile_active, 'mobile_ready':sum(bool(pool) for pool in relay.mobile.values()), 'idle_codes': len(relay.idle_hosts), 'pairs_active': relay.pairs_active,
                            'auth_fail': relay.auth_fail},
                    'udp': None,
                }
                obj = globals().get('_stats_udp_ref')
                if obj is not None:
                    data['udp'] = {
                        'hosts': len(obj.hosts), 'controllers': len(obj.controllers),
                        'dropped': obj.dropped, 'auth_fail': obj.auth_fail,
                        'quota_dropped': obj.quota_dropped,
                        'bytes_by_code': {k: v for k, v in sorted(obj.bytes_by_code.items())},
                    }
                folder = os.path.dirname(stats_path)
                if folder:
                    os.makedirs(folder, exist_ok=True)
                tmp = stats_path + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, stats_path)
            except Exception:
                pass
            await asyncio.sleep(10.0)
    stats_task = asyncio.create_task(stats_loop())
    log('listen tcp+udp %s:%d auth=%s quota_mb=%s' % (args.host, args.port, bool(secret), args.quota_mb))
    async with server:
        try:
            await server.serve_forever()
        finally:
            stats_task.cancel()
            udp_transport.close()


if __name__ == '__main__':
    asyncio.run(main())
