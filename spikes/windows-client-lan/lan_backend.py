"""Isolated Windows UI sidecar: TLS admission and TCP channel leases."""
import asyncio
import socket
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import ssl
import sys
import threading
import unicodedata
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import SimpleNamespace

TIMEOUT = 5
DISCOVERY_TIMEOUT = 1  # Leave room for socket setup and the full reply window.
ENGINE_GRACE = 10
APPROVAL = 25
HEARTBEAT = 3
CHANNELS = ('http', 'input', 'cursor')
CLIPBOARD = len(CHANNELS)
AUDIO = CLIPBOARD + 1
DROP = AUDIO + 1
LIMITS = (8, 1, 1, 1, 1, 1)
MANAGED_LIMITS = (8, 8, 8, 1, 1, 1)
OPEN, ATTACH, GRANT, ATTACHED = b'RCL1O', b'RCL1A', b'RCL1G', b'RCL1T'
AUTO_WIRE = b'RCL2O', b'RCL2A', b'RCL2G', b'RCL2T'
NAMED_OPEN = b'RCL2M'
MAX_DEVICE_NAME = 96  # Also bounds ASCII/base64 metadata on the UI pipe.
LOOPBACK = '127.0.0.1'
NETWORKS = tuple(map(ipaddress.ip_network, ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
WIRE_ERRORS = (OSError, asyncio.IncompleteReadError)


def check(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII):
        raise ValueError('invalid field')
    return value


def address(value):
    if not isinstance(value, str) or not value or len(value) > 64:
        raise ValueError('expected private IPv4 or IPv6')
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError('expected private IPv4 or loopback') from None
    if isinstance(ip, ipaddress.IPv4Address):
        if not any(ip in net for net in NETWORKS):
            raise ValueError('expected private IPv4 or loopback')
        return str(ip)
    if ip.ipv4_mapped is not None or getattr(ip, 'scope_id', None) is not None:
        raise ValueError('expected private IPv4 or IPv6')
    if ip.is_loopback or ip.is_private or (ip.is_global and not ip.is_multicast):
        if ip.is_multicast or ip.is_unspecified or ip.is_link_local or ip.is_site_local:
            raise ValueError('expected private IPv4 or IPv6')
        return str(ip)
    raise ValueError('expected private IPv4 or IPv6')


def auto_address(value):
    ip = address(value)
    if ':' not in ip and ip.rsplit('.', 1)[-1] in ('0', '255'):
        raise ValueError('expected a private unicast IPv4 address')
    return ip


def _windows_ipv6_addresses():
    """Active non-loopback IPv6 unicast addresses: (if_index, ip, suffix_origin, dad_state, valid_lifetime)."""
    if sys.platform != 'win32':
        return []
    import ctypes as c
    from ctypes.wintypes import DWORD, INT, ULONG, USHORT

    class SOCKADDR_IN6(c.Structure):
        _fields_ = [('family', USHORT), ('port', USHORT), ('flowinfo', ULONG),
                    ('addr', c.c_ubyte * 16), ('scope_id', ULONG)]

    class SOCKET_ADDRESS(c.Structure):
        _fields_ = [('lpSockaddr', c.c_void_p), ('iSockaddrLength', INT)]

    class UNICAST(c.Structure):
        _fields_ = [('length', ULONG), ('flags', DWORD), ('next', c.c_void_p),
                    ('address', SOCKET_ADDRESS), ('prefix_origin', INT),
                    ('suffix_origin', INT), ('dad_state', INT),
                    ('valid_lifetime', ULONG), ('preferred_lifetime', ULONG),
                    ('lease_lifetime', ULONG), ('on_link_prefix_length', c.c_ubyte)]

    class ADAPTER(c.Structure):
        _fields_ = [('length', ULONG), ('if_index', DWORD), ('next', c.c_void_p),
                    ('adapter_name', c.c_void_p), ('first_unicast', c.c_void_p),
                    ('first_anycast', c.c_void_p), ('first_multicast', c.c_void_p),
                    ('first_dns', c.c_void_p), ('dns_suffix', c.c_void_p),
                    ('description', c.c_void_p), ('friendly_name', c.c_void_p),
                    ('physical_address', c.c_ubyte * 8), ('physical_address_length', DWORD),
                    ('flags', DWORD), ('mtu', DWORD), ('if_type', DWORD), ('oper_status', DWORD)]

    get = c.WinDLL('iphlpapi.dll').GetAdaptersAddresses
    get.argtypes = (ULONG, ULONG, c.c_void_p, c.c_void_p, c.POINTER(ULONG))
    get.restype = ULONG
    size = ULONG(32768)
    buf = None
    error = 0
    for _ in range(3):
        buf = c.create_string_buffer(size.value)
        error = get(23, 0, None, buf, c.byref(size))
        if error != 111:  # ERROR_BUFFER_OVERFLOW
            break
    if error or buf is None:
        return []
    rows = []
    p = c.cast(buf, c.POINTER(ADAPTER))
    for _ in range(64):
        if not p or not p.contents.if_index:
            break
        a = p.contents
        if a.oper_status == 1 and a.if_type != 24 and a.first_unicast:
            u_ptr = c.cast(a.first_unicast, c.POINTER(UNICAST))
            for _ in range(64):
                if not u_ptr:
                    break
                u = u_ptr.contents
                if u.address.lpSockaddr and u.address.iSockaddrLength >= c.sizeof(SOCKADDR_IN6):
                    sa = c.cast(u.address.lpSockaddr, c.POINTER(SOCKADDR_IN6)).contents
                    if sa.family == 23:
                        rows.append((a.if_index, str(ipaddress.IPv6Address(bytes(sa.addr))),
                                     u.suffix_origin, u.dad_state, u.valid_lifetime))
                u_ptr = c.cast(u.next, c.POINTER(UNICAST)) if u.next else None
        p = c.cast(a.next, c.POINTER(ADAPTER)) if a.next else None
    return rows


def local_ipv6_for(listen_address):
    """Pick a stable local IPv6 unicast on the adapter that holds listen_address."""
    try:
        import lan_discovery
        index = next((i for ip, mask, i in lan_discovery._windows_addresses() if ip == listen_address), None)
        if index is None:
            return None
        good = []
        for if_index, ip, suffix, dad, valid in _windows_ipv6_addresses():
            addr = ipaddress.IPv6Address(ip)
            if if_index != index or valid == 0 or addr.is_link_local or addr.is_loopback:
                continue
            if dad not in (3, 4):  # deprecated or preferred, not tentative/duplicate
                continue
            good.append((0 if suffix != 5 else 1, 0 if addr.is_global else 1, suffix, ip))
        good.sort()
        return good[0][3] if good else None
    except Exception:
        return None


def port(value, minimum=1):
    if type(value) is not int or not minimum <= value <= 65535:
        raise ValueError('invalid port')
    return value


def fields(obj, *keys):
    if not isinstance(obj, dict) or obj.keys() != set(keys):
        raise ValueError('invalid fields')
    return SimpleNamespace(**obj)


def unique(pairs):
    output = dict(pairs)
    if len(output) != len(pairs):
        raise ValueError('duplicate field')
    return output


def load_config(path):
    root = Path(__file__).resolve().parent
    def protected_config():
        sys.path.insert(0, str(root))  # The embedded runtime omits the app directory.
        from lan_auto_identity import operator, read_private, require_private
        # A SYSTEM service may read its own machine-scoped identity (owner SYSTEM,
        # ACL SYSTEM only). Interactive users keep the original strict check.
        sid = operator(allow_system=True)
        require_private(path.parent, sid, directory=True)
        return read_private(path, sid)

    numeric_path = path.name.casefold().startswith('listen9-')
    if numeric_path:
        data = protected_config()
    else:
        with path.open('rb') as f:
            data = f.read(65537)
        if len(data) > 65536:
            raise ValueError('oversized config')
    obj = json.loads(data, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError('invalid config')
    if numeric_path and obj.get('numeric') is not True:
        raise ValueError('numeric config cannot change transport mode')
    if not numeric_path and obj.get('numeric') is True and protected_config() != data:
        raise ValueError('numeric config changed while loading')
    features = root / 'features'
    allow_clipboard = obj.pop('clipboard', (features / 'clipboard_file_session.py').is_file())
    allow_audio = obj.pop('audio', (features / 'rtc_audio.py').is_file())
    allow_drop = obj.pop('drop', (features / 'rtc_drop_session.py').is_file())
    if type(allow_clipboard) is not bool:
        raise ValueError('invalid clipboard setting')
    if type(allow_audio) is not bool:
        raise ValueError('invalid audio setting')
    if type(allow_drop) is not bool:
        raise ValueError('invalid forward-drop setting')
    auto = obj.pop('auto', False)
    numeric = obj.pop('numeric', False)
    if type(auto) is not bool or type(numeric) is not bool or (numeric and not auto):
        raise ValueError('invalid auto setting')
    if auto:
        obj.setdefault('peers', {})
    cfg = fields(obj, 'device_code', 'listen', 'tls', 'channels', 'peers')
    cfg.auto = None
    cfg.numeric = None
    cfg.device_name = None
    cfg.clipboard = None
    cfg.audio = None
    cfg.drop = None
    if allow_clipboard:
        if features.is_dir():
            sys.path.insert(0, str(features))
        from clipboard_file_session import exchange, validate_runtime
        validate_runtime()
        cfg.clipboard = exchange
        if numeric:
            from clipboard_file_session import exchange_broker_stream
            cfg.broker_clipboard = exchange_broker_stream
    if allow_audio:
        audio = {name: features / file for name, file in (
            ('audio_capture', 'rtc_audio_capture.exe'), ('audio_encoder', 'ffmpeg.exe'),
            ('audio_player', 'ffplay.exe'), ('audio_volume', 'rtc_audio_volume.exe'),
        )}
        if not (features / 'rtc_audio.py').is_file() or not all(p.is_file() for p in audio.values()):
            raise ValueError('incomplete audio assets')
        sys.path.insert(0, str(features))
        import rtc_audio
        cfg.audio = SimpleNamespace(module=rtc_audio, **audio)
        control = os.environ.get('RTC_LAN_AUDIO_CONTROLS')
        cfg.audio.control = Path(control) if control and Path(control).is_absolute() else None
        cfg.audio.windows = bool(cfg.audio.control and os.environ.get('RTC_LAN_AUDIO_WINDOWS') == '1')
    if allow_drop:
        helper = features / 'resolve.exe'
        if not helper.is_file() or not (features / 'rtc_drop_session.py').is_file():
            raise ValueError('incomplete forward-drop assets')
        sys.path.insert(0, str(features))
        sys.path.insert(0, str(root / 'engine/tools'))
        import rtc_drop_session
        mailbox = os.environ.get('RTC_LAN_DROP_MAILBOX')
        cfg.drop = SimpleNamespace(module=rtc_drop_session, helper=helper,
                                  mailbox=Path(mailbox) if mailbox and Path(mailbox).is_absolute() else None)
    listen = fields(cfg.listen, 'address', 'port')
    cfg.listen = (auto_address if auto else address)(listen.address), port(listen.port, 0)
    cfg.listen6 = None
    forced6 = os.environ.get('RTC_LISTEN6')
    if forced6 is not None and forced6.strip():
        cfg.listen6 = None if forced6.strip().lower() in ('0', 'off', 'none') else address(forced6.strip())
    elif ':' not in cfg.listen[0] and not cfg.listen[0].startswith('127.'):
        cfg.listen6 = local_ipv6_for(cfg.listen[0])
    if cfg.channels is None:
        # Embedded Python uses an isolated ._pth and omits the script directory.
        sys.path.insert(0, str(root))
        bundle = root / 'engine'
        from lan_engine import ManagedEngine
        encoder = root / 'viewer/vplenc-combined.exe'
        if not encoder.is_file():
            encoder = bundle / 'vplenc-trial.exe'
        cfg.engine = lambda: ManagedEngine(bundle / 'tools', encoder)
    else:
        channels = fields(cfg.channels, *CHANNELS)
        cfg.channels = tuple(port(getattr(channels, name)) for name in CHANNELS)
        cfg.engine = None
    if auto:
        if cfg.peers != {}:
            raise ValueError('auto identity cannot use provisioned peers')
        sys.path.insert(0, str(root))  # Embedded Python can omit the script directory.
        from lan_auto_auth import Identity, valid_code
        import lan_discovery
        tls = fields(cfg.tls, 'cert', 'key')
        if numeric:
            from cryptography import x509
            from cryptography.hazmat.primitives import serialization
            from lan_auto_auth import valid_leaf
            from lan_auto_identity import CERT, KEY, operator, read_private, require_private
            broker = root / 'rtc-lan-auth9.exe'
            if not broker.is_file() or (tls.cert, tls.key) != (CERT, KEY):
                raise ValueError('numeric identity requires bundled broker and private local identity')
            check(cfg.device_code, r'[0-9]{9}')
            sid = operator(allow_system=True)
            cert, key = path.parent / CERT, path.parent / KEY
            public = valid_leaf(x509.load_pem_x509_certificate(read_private(cert, sid)))
            require_private(key, sid)
            pin = hashlib.sha256(public.public_bytes(serialization.Encoding.DER,
                                                       serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
            cfg.numeric = SimpleNamespace(broker=broker, cert=cert, key=key, pin=pin)
            cfg.device_name = device_name_bytes(os.environ.get('RTC_LAN_DEVICE_NAME') or os.environ.get('COMPUTERNAME', 'Windows'))
            cfg.pins = {}
            cfg.discovery = lan_discovery
            return cfg
        cfg.auto = Identity(cfg.device_code, path.parent / tls.cert, path.parent / tls.key)
        ui_name = os.environ.get('RTC_LAN_DEVICE_NAME')
        if ui_name is not None:
            cfg.device_name = device_name_bytes(ui_name)
        cfg.valid_code = valid_code
        cfg.discovery = lan_discovery
        cfg.contexts = cfg.auto.contexts
        cfg.pins = {}
        return cfg
    check(cfg.device_code, r'[0-9]{9}')
    tls = fields(cfg.tls, 'ca', 'cert', 'key')
    cfg.contexts = []
    for server in (False, True):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.options |= ssl.OP_NO_TICKET
        if server:
            ctx.num_tickets = 0
        ctx.load_verify_locations(str(path.parent / tls.ca))
        ctx.load_cert_chain(str(path.parent / tls.cert), str(path.parent / tls.key), password=lambda: '')
        cfg.contexts.append(ctx)
    if not isinstance(cfg.peers, dict) or not 1 <= len(cfg.peers) <= 64:
        raise ValueError('invalid peers')
    cfg.pins = {}
    for code, obj in cfg.peers.items():
        check(code, r'[0-9]{9}')
        p = fields(obj, 'address', 'port', 'server_name', 'pin')
        p.address, p.port = address(p.address), port(p.port)
        p.server_name = check(p.server_name, r'[a-zA-Z0-9.\-]{1,253}')
        p.pin = bytes.fromhex(check(p.pin, r'[a-fA-F0-9]{64}'))
        if code == cfg.device_code or p.pin in cfg.pins:
            raise ValueError('ambiguous peer')
        cfg.pins[p.pin] = code
        cfg.peers[code] = p
    return cfg


def fingerprint(writer):
    tls = writer.get_extra_info('ssl_object')
    return hashlib.sha256(tls.getpeercert(binary_form=True)).digest()


def device_name_bytes(name):
    raw = name.encode('utf-8')
    if (not name.strip() or len(raw) > MAX_DEVICE_NAME or
            any(unicodedata.category(ch).startswith('C') or ord(ch) in (0x2028, 0x2029) for ch in name)):
        raise ValueError('invalid device name')
    return raw


async def receive_device_name(reader):
    size = (await reader.readexactly(1))[0]
    if not 1 <= size <= MAX_DEVICE_NAME:
        raise ConnectionError('invalid device name length')
    try:
        return device_name_bytes((await reader.readexactly(size)).decode('utf-8'))
    except ValueError as e:
        raise ConnectionError('invalid device name') from e


def device_metadata(code, pin, name):
    return () if name is None else (code, pin.hex(), base64.b64encode(name).decode('ascii'))


async def send(writer, data):
    writer.write(data)
    await writer.drain()


async def expect(reader, expected):
    if await reader.readexactly(len(expected)) != expected:
        raise ConnectionError


def abort(writer):
    writer.transport.abort()


class Lease:
    def __init__(self, task, pin, *, incoming, managed=False):
        self.task, self.pin, self.incoming = task, pin, incoming
        self.limits = MANAGED_LIMITS if managed else LIMITS
        self.token = None
        self.decision = None
        self.closed = False
        self.listeners = []
        self.children = {}
        self.local_ports = ()
        self.engine = None
        self.sources = ()
        self.drop_slot = None

    def revoke(self):
        if self.closed:
            return
        self.closed = True
        self.token = None
        for server in self.listeners:
            server.close()
        for task in self.children:
            task.cancel()

    def enter(self, index):
        if self.closed or list(self.children.values()).count(index) >= self.limits[index]:
            return False
        self.children[asyncio.current_task()] = index
        return True


class Backend:
    def __init__(self, cfg):
        self.cfg = cfg
        self.password = None
        self.lease = None
        self.workers = set()
        self.stopping = False
        self.global_attempts = deque()
        self.attempts = {pin: deque() for pin in cfg.pins}
        self.open_marker, self.attach_marker, self.grant_marker, self.attached_marker = (
            AUTO_WIRE if cfg.auto else (OPEN, ATTACH, GRANT, ATTACHED))
        self.device_name = cfg.device_name
        if self.device_name is not None:
            self.open_marker = NAMED_OPEN

    @staticmethod
    def event(*tokens):
        print(*tokens, flush=True)

    def password_ok(self, pin, candidate):
        now = asyncio.get_running_loop().time()
        limits = [(self.global_attempts, 20), (self.attempts[pin], 5)]
        for q, _ in limits:
            while q and now - q[0] >= 60:
                q.popleft()
        if any(len(q) >= limit for q, limit in limits):
            return False
        for q, _ in limits:
            q.append(now)
        return hmac.compare_digest(self.password, candidate)

    def auto_attempt_ok(self, pin):
        now = asyncio.get_running_loop().time()
        cutoff = now - 60
        while self.global_attempts and self.global_attempts[0] <= cutoff:
            self.global_attempts.popleft()
        # Auto identities are not preprovisioned. Only allocate a bucket for an
        # attempt within the global limit, and drop expired buckets.
        for old_pin, attempts in tuple(self.attempts.items()):
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if not attempts:
                del self.attempts[old_pin]
        if len(self.global_attempts) >= 20:
            return False
        attempts = self.attempts.setdefault(pin, deque())
        if len(attempts) >= 5:
            return False
        self.global_attempts.append(now)
        attempts.append(now)
        return True

    async def dial(self, peer):
        if self.cfg.auto:
            rd, wr = await asyncio.open_connection(peer.address, peer.port, ssl=self.cfg.contexts[0],
                            server_hostname='', local_addr=(self.cfg.listen[0], 0),
                            ssl_handshake_timeout=TIMEOUT, ssl_shutdown_timeout=1)
            proved = False
            try:
                peer.pin = await self.cfg.auto.prove(rd, wr, peer.code, peer.pin)
                proved = True
                return rd, wr
            finally:
                if not proved:
                    abort(wr)
        rd, wr = await asyncio.open_connection(peer.address, peer.port, ssl=self.cfg.contexts[0],
                        server_hostname=peer.server_name, ssl_handshake_timeout=TIMEOUT, ssl_shutdown_timeout=1)
        if not hmac.compare_digest(fingerprint(wr), peer.pin):
            abort(wr)
            raise ConnectionError
        return rd, wr

    async def finish(self, lease, writer):
        if writer:
            abort(writer)
        lease.revoke()
        try:
            await asyncio.gather(*lease.children, return_exceptions=True)
            if lease.drop_slot is not None:
                lease.drop_slot.clear()
            for server in lease.listeners:
                await server.wait_closed()
            if lease.engine is not None:
                await asyncio.to_thread(lease.engine.close)
        finally:
            if self.lease is lease:
                self.lease = None
                if not self.stopping:
                    self.event('CLOSED')

    async def permit(self, rd, lease, code):
        lease.decision = asyncio.get_running_loop().create_future()
        early = asyncio.create_task(rd.read(1))
        self.event('REQUEST', code)
        try:
            done, _ = await asyncio.wait((lease.decision, early), timeout=APPROVAL,
                                         return_when=asyncio.FIRST_COMPLETED)
            return (lease.decision in done and not early.done() and not rd.at_eof()
                    and lease.decision.result() and not lease.closed)
        finally:
            lease.decision.cancel()
            early.cancel()
            await asyncio.gather(early, return_exceptions=True)

    async def incoming(self, rd, wr):
        task = asyncio.current_task()
        if self.stopping or len(self.workers) >= 32:
            abort(wr)
            return
        self.workers.add(task)
        lease = None
        try:
            async with asyncio.timeout(TIMEOUT):
                if self.cfg.auto:
                    pin, requester = await self.cfg.auto.authenticate(rd, wr)
                else:
                    pin = fingerprint(wr)
                    if pin not in self.cfg.pins:
                        return
                    requester = self.cfg.pins[pin]
                marker = await rd.readexactly(len(OPEN))
                if marker == self.open_marker:
                    requested = await rd.readexactly(len(self.cfg.device_code))
                    mode = await rd.readexactly(1)
                    password = await rd.readexactly(6) if mode == b'P' else None
                elif marker == self.attach_marker:
                    token = await rd.readexactly(32)
                    index = (await rd.readexactly(1))[0]
                else:
                    return
            if marker == self.attach_marker:
                await self.attach(rd, wr, pin, token, index)
                return
            if (self.stopping or self.lease is not None or requested != self.cfg.device_code.encode('ascii')
                    or mode not in (b'P', b'A') or (mode == b'P' and self.password is None)):
                return
            if self.cfg.auto:
                if not self.auto_attempt_ok(pin):
                    return
                if mode == b'P' and (not password.isdigit() or not hmac.compare_digest(self.password, password)):
                    return
            elif mode == b'P' and (not password.isdigit() or not self.password_ok(pin, password)):
                return
            lease = self.lease = Lease(task, pin, incoming=True, managed=self.cfg.engine is not None)
            if mode == b'A' and not await self.permit(rd, lease, requester):
                return
            if lease.closed:
                return
            # The other endpoint receives the local label only after consent.
            # Labels are presentation metadata; the authenticated pin is authoritative.
            remote_name = None
            if self.device_name is not None:
                async with asyncio.timeout(TIMEOUT):
                    await send(wr, bytes([len(self.device_name)]) + self.device_name)
                    remote_name = await receive_device_name(rd)
            if self.cfg.engine:
                lease.engine = self.cfg.engine()
                async with asyncio.TaskGroup() as group:
                    start = group.create_task(lease.engine.start())
                    early = group.create_task(rd.read(1))
                    done, _ = await asyncio.wait((start, early), return_when=asyncio.FIRST_COMPLETED)
                    if early in done or rd.at_eof():
                        start.cancel()
                    early.cancel()
                if start.cancelled() or early in done or rd.at_eof():
                    return
                lease.sources = start.result()
            else:
                lease.sources = self.cfg.channels
            lease.token = secrets.token_bytes(32)
            async with asyncio.timeout(TIMEOUT):
                await send(wr, self.grant_marker + lease.token)
            self.event('HOST', *device_metadata(requester, pin, remote_name))
            while True:
                async with asyncio.timeout(HEARTBEAT + 2 * TIMEOUT):
                    await expect(rd, b'K')
                    if lease.engine is not None and not lease.engine.healthy():
                        return
                    await send(wr, b'K')
        except WIRE_ERRORS:
            pass
        except ExceptionGroup:
            self.event('ERROR', 'ENGINE_START')
        finally:
            try:
                if lease:
                    await self.finish(lease, wr)
                else:
                    abort(wr)
            finally:
                self.workers.discard(task)

    async def outgoing(self, code, password, lease):
        wr = None
        try:
            if self.cfg.auto:
                try:
                    async with asyncio.timeout(TIMEOUT):
                        endpoint = await self.cfg.discovery.resolve(code, listen_address=self.cfg.listen[0],
                                                                    timeout=DISCOVERY_TIMEOUT)
                    if endpoint is None:
                        raise ConnectionError('unresolved device')
                    ip, destination_port = endpoint
                    peer = SimpleNamespace(address=auto_address(ip), port=port(destination_port), code=code, pin=None)
                except (ValueError, TypeError) as exc:
                    raise ConnectionError('invalid discovery endpoint') from exc
                if peer.address.startswith('127.') != self.cfg.listen[0].startswith('127.'):
                    raise ConnectionError('discovery endpoint is outside the selected interface scope')
            else:
                peer = self.cfg.peers[code]
            async with asyncio.timeout(TIMEOUT):
                rd, wr = await self.dial(peer)
                if self.cfg.auto:
                    lease.pin = peer.pin
                mode = b'A' if password == '-' else b'P' + password.encode('ascii')
                await send(wr, self.open_marker + code.encode('ascii') + mode)
            async with asyncio.timeout(TIMEOUT + ENGINE_GRACE + (APPROVAL if password == '-' else 0)):
                remote_name = None
                if self.device_name is not None:
                    remote_name = await receive_device_name(rd)
                    await send(wr, bytes([len(self.device_name)]) + self.device_name)
                await expect(rd, self.grant_marker)
                lease.token = await rd.readexactly(32)
            for index in range(len(CHANNELS)):
                def on_local(reader, writer, index=index):
                    # Before VIEW, or after server.close raced a queued accept, fail closed.
                    if lease.closed or not lease.local_ports:
                        abort(writer)
                    else:
                        asyncio.create_task(self.local(reader, writer, lease, peer, index))
                server = await asyncio.start_server(on_local, LOOPBACK, 0, backlog=16)
                lease.listeners.append(server)
            lease.local_ports = tuple(s.sockets[0].getsockname()[1] for s in lease.listeners)
            self.event('VIEW', *lease.local_ports, *device_metadata(code, lease.pin, remote_name))
            if self.cfg.clipboard:
                asyncio.create_task(self.outgoing_clipboard(lease, peer))
            if self.cfg.audio and self.cfg.audio.control:
                asyncio.create_task(self.outgoing_audio(lease, peer))
            if self.cfg.drop and self.cfg.drop.mailbox:
                asyncio.create_task(self.outgoing_drop(lease, peer))
            while True:
                async with asyncio.timeout(TIMEOUT):
                    await send(wr, b'K')
                    await expect(rd, b'K')
                    # Catch EOF even during the heartbeat interval.
                    try:
                        async with asyncio.timeout(HEARTBEAT):
                            await rd.read(1)
                    except TimeoutError:
                        continue
                    raise ConnectionError
        except WIRE_ERRORS:
            if not lease.local_ports and not lease.closed:
                self.event('ERROR', 'NOT_ADMITTED')
        finally:
            await self.finish(lease, wr)

    async def exchange_clipboard(self, lease, reader, writer, pin):
        await self.cfg.clipboard(reader, writer, pin=pin.hex(), images=True)

    async def outgoing_clipboard(self, lease, peer):
        if not lease.enter(CLIPBOARD):
            return
        writer = None
        try:
            reader, writer = await self.open_attachment(lease, peer, CLIPBOARD)
            await self.exchange_clipboard(lease, reader, writer, peer.pin)
        except (OSError, EOFError, ValueError, RuntimeError, ExceptionGroup):
            pass  # A failed clipboard must not terminate video and input.
        finally:
            if writer:
                abort(writer)
            lease.children.pop(asyncio.current_task(), None)

    async def outgoing_audio(self, lease, peer):
        if not lease.enter(AUDIO):
            return
        writer = None
        try:
            reader, writer = await self.open_attachment(lease, peer, AUDIO)
            cfg = self.cfg.audio
            if cfg.windows:
                await cfg.module.play_windows(cfg, reader, cfg.control)
            else:
                await cfg.module.play_stream(cfg, reader, lambda _: None, cfg.control)
        except (OSError, EOFError, ValueError, RuntimeError):
            pass  # Playback failure is not a reason to drop the desktop.
        finally:
            if writer:
                abort(writer)
            lease.children.pop(asyncio.current_task(), None)

    async def outgoing_drop(self, lease, peer):
        if not lease.enter(DROP):
            return
        cfg = self.cfg.drop
        marker = cfg.mailbox / 'ready'
        pending = cfg.mailbox / 'pending'

        @asynccontextmanager
        async def open_channel():
            reader, writer = await self.open_attachment(lease, peer, DROP)
            try:
                yield reader, writer
            finally:
                abort(writer)

        async def transfer(point, paths):
            return await cfg.module.transfer_pinned(open_channel, point, paths)

        try:
            pending.unlink(missing_ok=True)
            marker.touch(exist_ok=False)
            await cfg.module.watch_mailbox(cfg.mailbox, lambda _: None, transfer)
        except (OSError, EOFError, ValueError, RuntimeError):
            pass
        finally:
            for path in (marker, pending):
                with suppress(OSError):
                    path.unlink(missing_ok=True)
            lease.children.pop(asyncio.current_task(), None)

    async def attach(self, rd, wr, pin, token, index):
        lease = self.lease
        if (index >= len(LIMITS) or (index == CLIPBOARD and not self.cfg.clipboard)
                or (index == AUDIO and not self.cfg.audio)
                or (index == DROP and not self.cfg.drop)
                or not lease or not lease.incoming or lease.closed
                or lease.pin != pin or lease.token is None or not hmac.compare_digest(lease.token, token)
                or not lease.enter(index)):
            return
        local = None
        try:
            if index == CLIPBOARD:
                async with asyncio.timeout(TIMEOUT):
                    await send(wr, self.attached_marker)
                if not lease.closed:
                    try:
                        await self.exchange_clipboard(lease, rd, wr, pin)
                    except (OSError, EOFError, ValueError, RuntimeError, ExceptionGroup):
                        pass
                return
            if index == AUDIO:
                async with asyncio.timeout(TIMEOUT):
                    await send(wr, self.attached_marker)
                cfg = self.cfg.audio
                try:
                    await cfg.module.until_disconnect(rd, cfg.module.host(cfg, wr, lambda: not lease.closed))
                except (OSError, EOFError, ValueError, RuntimeError):
                    pass
                return
            if index == DROP:
                cfg = self.cfg.drop
                if lease.drop_slot is None:
                    lease.drop_slot = cfg.module.ResumeSlot()
                async with asyncio.timeout(TIMEOUT):
                    await send(wr, self.attached_marker)
                try:
                    await cfg.module.host_resume(rd, wr, lambda p: cfg.module.resolve_on_host(cfg.helper, p),
                                                 lambda: not lease.closed, lease.drop_slot)
                except (OSError, EOFError, ValueError, RuntimeError):
                    pass
                return
            async with asyncio.timeout(TIMEOUT):
                source = lease.sources[index]
                if source is None or (index == 1 and lease.engine is not None and not lease.engine.healthy()):
                    return
                lr, local = await asyncio.open_connection(LOOPBACK, source)
                if lease.closed:
                    return
                await send(wr, self.attached_marker)
            await relay(rd, wr, lr, local)
        finally:
            if local:
                abort(local)
            lease.children.pop(asyncio.current_task(), None)

    async def open_attachment(self, lease, peer, index):
        writer = None
        try:
            async with asyncio.timeout(TIMEOUT):
                if lease.closed:
                    raise ConnectionError('desktop disconnected')
                reader, writer = await self.dial(peer)
                if lease.closed:
                    raise ConnectionError('desktop disconnected')
                await send(writer, self.attach_marker + lease.token + bytes([index]))
                await expect(reader, self.attached_marker)
            if lease.closed:
                raise ConnectionError('desktop disconnected')
            return reader, writer
        except BaseException:
            if writer:
                abort(writer)
            raise

    async def local(self, rd, wr, lease, peer, index):
        tunnel = None
        try:
            if not lease.enter(index):
                return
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

    def end(self):
        if self.lease and not self.lease.closed:
            self.lease.revoke()
            self.lease.task.cancel()

    def command(self, words):
        match words:
            case ['PASSWORD', '-']:
                self.password = None
            case ['PASSWORD', pwd] if re.fullmatch(r'[0-9]{6}', pwd, re.ASCII):
                self.password = pwd.encode('ascii')
            case ['CONNECT', code, pwd] if pwd == '-' or re.fullmatch(r'[0-9]{6}', pwd, re.ASCII):
                if self.lease:
                    self.event('ERROR', 'BUSY')
                elif self.cfg.auto:
                    if code == self.cfg.device_code or not self.cfg.valid_code(code):
                        self.event('ERROR', 'UNKNOWN_DEVICE')
                    else:
                        lease = self.lease = Lease(None, None, incoming=False, managed=self.cfg.engine is not None)
                        lease.task = asyncio.create_task(self.outgoing(code, pwd, lease))
                elif code not in self.cfg.peers:
                    self.event('ERROR', 'UNKNOWN_DEVICE')
                else:
                    lease = self.lease = Lease(None, self.cfg.peers[code].pin, incoming=False, managed=self.cfg.engine is not None)
                    lease.task = asyncio.create_task(self.outgoing(code, pwd, lease))
            case ['ACCEPT' | 'REJECT' as action]:
                d = self.lease.decision if self.lease else None
                if d is None or d.done() or self.lease.closed:
                    self.event('ERROR', 'NO_REQUEST')
                else:
                    d.set_result(action == 'ACCEPT')
            case ['END']:
                self.end()
            case _:
                self.event('ERROR', 'BAD_COMMAND')

    async def run(self):
        server = await asyncio.start_server(self.incoming, *self.cfg.listen, ssl=self.cfg.contexts[1],
                     ssl_handshake_timeout=TIMEOUT, ssl_shutdown_timeout=1, backlog=32)
        discovery = None
        try:
            if self.cfg.auto:
                try:
                    async with asyncio.timeout(TIMEOUT):
                        discovery = await self.cfg.discovery.start(code=self.cfg.device_code, address=self.cfg.listen[0],
                                                                   port=server.sockets[0].getsockname()[1])
                except ValueError as exc:
                    raise OSError('invalid discovery binding') from exc
            queue = asyncio.Queue(maxsize=1)
            threading.Thread(target=read_commands, args=(asyncio.get_running_loop(), queue), daemon=True).start()
            if self.device_name is None:
                self.event('READY')
            else:
                self.event('READY', self.cfg.auto.pin.hex())
            while True:
                words = await queue.get()
                if words is None or words == ['QUIT']:
                    break
                self.command(words)
                # Let newly scheduled control tasks enter their try/finally before END.
                await asyncio.sleep(0)
        finally:
            self.stopping = True
            server.close()
            if discovery is not None:
                with suppress(OSError):
                    discovery.close()
            self.end()
            tasks = self.workers | ({self.lease.task} if self.lease else set())
            # Do not cancel a lease task twice while it is cleaning up.
            for task in tasks - ({self.lease.task} if self.lease else set()):
                if not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await server.wait_closed()


def nodelay(writer):
    """Small writes on these tunnels must not wait for Nagle + delayed ACK.

    Every mouse move is a 15-20 byte line; with Nagle on, a burst can sit for up to
    ~200 ms waiting for an ACK, which the user feels as the pointer trailing behind.
    """
    try:
        sock = writer.get_extra_info('socket')
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except (OSError, ValueError, AttributeError):
        pass


INPUT_CHANNEL = CHANNELS.index('input')
DSCP_EF = 0xB8   # expedited forwarding (46) << 2: interactive traffic wins the Wi-Fi queue


def dscp(writer, tos=DSCP_EF):
    """Mark a tunnel socket so the access point does not queue pointer data behind video."""
    try:
        sock = writer.get_extra_info('socket')
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
    except (OSError, ValueError, AttributeError):
        pass


async def relay(a, aw, b, bw):
    async def pump(reader, writer):
        while chunk := await reader.read(65536):
            async with asyncio.timeout(TIMEOUT):
                await send(writer, chunk)

    nodelay(aw)
    nodelay(bw)
    tasks = [asyncio.create_task(pump(a, bw)), asyncio.create_task(pump(b, aw))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    if any(result is None for result in results):
        # On normal EOF, flush bytes already queued in both transports. On
        # revocation the owner cancels this wait and aborts both in its finally.
        aw.close()
        bw.close()
        with suppress(*WIRE_ERRORS):
            async with asyncio.timeout(TIMEOUT):
                await asyncio.gather(aw.wait_closed(), bw.wait_closed())


def read_commands(loop, queue):
    # Windows subprocess pipes are not selectable. Avoid holding Python buffered
    # stdin's lock in a daemon thread during process shutdown.
    def publish(words):
        asyncio.run_coroutine_threadsafe(queue.put(words), loop).result()

    pending = bytearray()
    overlong = False
    try:
        while chunk := os.read(sys.stdin.fileno(), 256):
            for byte in chunk:
                if byte != 10:
                    if len(pending) < 256:
                        pending.append(byte)
                    else:
                        overlong = True
                    continue
                try:
                    words = [] if overlong else pending.decode('ascii').removesuffix(chr(13)).split(' ')
                except UnicodeDecodeError:
                    words = []
                publish(words)
                if words == ['QUIT']:
                    return
                pending.clear()
                overlong = False
    except OSError:
        pass
    publish(None)


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError
        cfg = load_config(Path(sys.argv[1]).absolute())
        if cfg.numeric is not None:
            from lan_numeric_backend import NumericBackend
            backend = NumericBackend(cfg)
        else:
            backend = Backend(cfg)
    except (OSError, TypeError, ValueError, RecursionError, ImportError, AttributeError):
        Backend.event('ERROR', 'BAD_CONFIG')
        return 2
    try:
        asyncio.run(backend.run())
    except OSError:
        Backend.event('ERROR', 'BACKEND_IO')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
