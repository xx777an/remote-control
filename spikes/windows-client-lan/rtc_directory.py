"""Tiny device-code -> last-seen LAN address directory for cross-site RTC.

Locator only (same trust level as UDP LAN discovery): returns an untrusted IP:port,
the controller still authenticates the peer with TLS certificate/PIN.  Hosts on
LAN and on the Headscale/Tailscale site routes both reach this service on N305.
"""
import argparse, ipaddress, json, os, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

TTL = 150.0
AUTH_TOKEN = ''
LOCK = threading.Lock()
ENTRIES = {}  # code -> (address, port, address6, port6, mono_time)
DEVICES = {}  # code -> {name, address, port, address6, port6, last_seen} (persisted for admin UI)
DEVICES_FILE = ''
WAKE = {}  # code -> (mac, token)
WAKE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wake-registry.json')
RELAY_AUTH_FILE = os.environ.get('RTC_RELAY_AUTH_FILE', '') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'relay-auth.txt')
WAKE_RE = re.compile(r'^[0-9a-f]{64}$')
MAC_RE = re.compile(r'^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$')
WAKE_LAST = {}


def _load_wake():
    try:
        with open(WAKE_FILE, encoding='utf-8') as f:
            obj = json.load(f)
        for code, row in obj.items():
            if CODE_RE.fullmatch(code) and isinstance(row, list) and len(row) == 2 and MAC_RE.fullmatch(row[0]) and WAKE_RE.fullmatch(row[1]):
                WAKE[code] = (row[0].replace('-', ':').upper(), row[1])
    except (OSError, ValueError, TypeError):
        pass


def _save_wake():
    try:
        tmp = WAKE_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({k: list(v) for k, v in WAKE.items()}, f)
        os.replace(tmp, WAKE_FILE)
    except OSError:
        pass


def _clean_device_name(value):
    if not isinstance(value, str):
        return ''
    try:
        value = value.strip()
        if not value or len(value.encode('utf-8')) > 96:
            return ''
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            return ''
        return value
    except (UnicodeError, ValueError):
        return ''


def _load_devices():
    if not DEVICES_FILE:
        return
    try:
        with open(DEVICES_FILE, encoding='utf-8') as f:
            obj = json.load(f)
        rows = obj.get('devices') if isinstance(obj, dict) else obj
        if not isinstance(rows, dict):
            return
        for code, row in rows.items():
            if not isinstance(code, str) or not CODE_RE.fullmatch(code) or not isinstance(row, dict):
                continue
            address = row.get('address')
            port = row.get('port')
            last_seen = row.get('last_seen')
            if not _valid_address(address) or type(port) is not int or not 1 <= port <= 65535:
                continue
            if type(last_seen) not in (int, float):
                continue
            address6 = row.get('address6') or None
            port6 = row.get('port6') or None
            if address6 is not None or port6 is not None:
                if not _valid_address6(address6) or type(port6) is not int or not 1 <= port6 <= 65535:
                    address6, port6 = None, None
                else:
                    address6 = str(ipaddress.IPv6Address(address6))
            DEVICES[code] = {
                'name': _clean_device_name(row.get('name')),
                'address': str(ipaddress.ip_address(address)), 'port': port,
                'address6': address6, 'port6': port6, 'last_seen': float(last_seen),
            }
        if len(DEVICES) > 512:
            keep = sorted(DEVICES.items(), key=lambda kv: kv[1].get('last_seen', 0), reverse=True)[:512]
            DEVICES.clear(); DEVICES.update(dict(keep))
    except (OSError, ValueError, TypeError):
        pass


def _save_devices():
    if not DEVICES_FILE:
        return
    try:
        folder = os.path.dirname(os.path.abspath(DEVICES_FILE))
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = DEVICES_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'protocol': 1, 'devices': DEVICES}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, DEVICES_FILE)
    except OSError:
        pass


def _device_rows():
    now = time.time()
    mono = time.monotonic()
    with LOCK:
        rows = [dict(code=k, **dict(v)) for k, v in DEVICES.items()]
        online = {k for k, v in ENTRIES.items() if mono - v[4] <= TTL}
    for row in rows:
        row['online'] = row['code'] in online
    rows.sort(key=lambda r: (not r.get('online'), -float(r.get('last_seen') or 0), r['code']))
    return rows


def _send_wake(mac):
    import socket
    raw = bytes(int(x, 16) for x in mac.split(':'))
    packet = b'\xff' * 6 + raw * 16
    targets = ['255.255.255.255']
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith('127.') or ip.startswith('169.254.'):
                continue
            parts = ip.split('.')
            if len(parts) == 4:
                b = '.'.join(parts[:3]) + '.255'
                if b not in targets:
                    targets.append(b)
    except OSError:
        pass
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            for port in (9, 7):
                try:
                    sock.sendto(packet, (target, port))
                    sent += 1
                except OSError:
                    pass
    return sent
CODE_RE = re.compile(r'^[0-9]{9}$')


def _valid_address(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
            return False
        return ip.is_private
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return False
    if ip.ipv4_mapped is not None or getattr(ip, 'scope_id', None) is not None:
        return False
    return ip.is_private or ip.is_global


def _valid_address6(value):
    try:
        ip = ipaddress.IPv6Address(value)
    except (ValueError, TypeError):
        return False
    if getattr(ip, 'scope_id', None) is not None or ip.ipv4_mapped is not None:
        return False
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_site_local:
        return False
    return ip.is_private or ip.is_global



def mobile_ticket(secret, code, role, now=None):
    import hmac, secrets
    tag = '%d.%s' % (int(time.time() if now is None else now), secrets.token_hex(12))
    msg = ('rtc-mobile-1:%s:%s:%s' % (role, code, tag)).encode('ascii')
    return tag + '.' + hmac.digest(secret, msg, 'sha256').hex()


class Handler(BaseHTTPRequestHandler):
    server_version = 'rtc-dir/1'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/rtc-dir/health':
            return self._send(200, {'ok': True})
        if u.path == '/internal/devices':
            if self.client_address[0] not in ('127.0.0.1', '::1'):
                return self._send(403, {'error': 'forbidden'})
            return self._send(200, {'devices': _device_rows(), 'ttl': TTL, 'now': int(time.time())})
        if u.path == '/rtc-dir/resolve':
            code = (parse_qs(u.query).get('code') or [''])[0]
            if not CODE_RE.fullmatch(code):
                return self._send(400, {'error': 'bad code'})
            now = time.monotonic()
            with LOCK:
                ent = ENTRIES.get(code)
                if ent and now - ent[4] <= TTL:
                    reply = {'address': ent[0], 'port': ent[1]}
                    if ent[2]:
                        reply['address6'] = ent[2]
                        reply['port6'] = ent[3]
                    if parse_qs(u.query).get('mobile') == ['1']:
                        # Only a single-use relay slot; live gateway TLS and login are still required.
                        try:
                            with open(RELAY_AUTH_FILE, 'rb') as f:
                                secret = f.read().strip()
                            if secret:
                                reply['slot'] = mobile_ticket(secret, code, 'MDIAL')
                        except (ImportError, OSError):
                            pass
                    return self._send(200, reply)
                if ent:
                    ENTRIES.pop(code, None)
            return self._send(404, {'error': 'not found'})
        return self._send(404, {'error': 'not found'})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == '/rtc-dir/wake':
            try:
                n = int(self.headers.get('Content-Length', '0'))
                if n <= 0 or n > 512:
                    return self._send(400, {'error': 'bad length'})
                obj = json.loads(self.rfile.read(n).decode('utf-8'))
                code = obj.get('code'); token = obj.get('token')
                if not isinstance(code, str) or not CODE_RE.fullmatch(code) or not isinstance(token, str):
                    return self._send(400, {'error': 'bad fields'})
                with LOCK:
                    row = WAKE.get(code)
                import hmac
                if not row or not hmac.compare_digest(row[1], token):
                    return self._send(403, {'error': 'forbidden'})
                now = time.monotonic()
                with LOCK:
                    last = WAKE_LAST.get(code, 0.0)
                    if now - last < 3.0:
                        return self._send(200, {'ok': True, 'throttled': True})
                    WAKE_LAST[code] = now
                _send_wake(row[0])
                return self._send(200, {'ok': True})
            except (ValueError, TypeError, UnicodeDecodeError):
                return self._send(400, {'error': 'bad json'})
        if u.path != '/rtc-dir/register':
            return self._send(404, {'error': 'not found'})
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if n <= 0 or n > 4096:
                return self._send(400, {'error': 'bad length'})
            obj = json.loads(self.rfile.read(n).decode('utf-8'))
            code = obj.get('code')
            name = _clean_device_name(obj.get('name'))
            address = obj.get('address')
            port = obj.get('port')
            address6 = obj.get('address6')
            port6 = obj.get('port6')
            if (not isinstance(code, str) or not CODE_RE.fullmatch(code)
                    or not _valid_address(address)
                    or type(port) is not int or not 1 <= port <= 65535):
                return self._send(400, {'error': 'bad fields'})
            if address6 is not None or port6 is not None:
                if (not _valid_address6(address6)
                        or type(port6) is not int or not 1 <= port6 <= 65535):
                    return self._send(400, {'error': 'bad fields'})
                address6 = str(ipaddress.IPv6Address(address6))
            address = str(ipaddress.ip_address(address))
        except (ValueError, TypeError, UnicodeDecodeError):
            return self._send(400, {'error': 'bad json'})
        if AUTH_TOKEN:
            got = (self.headers.get('X-Dir-Token') or '').strip()
            import hmac
            if not hmac.compare_digest(got, AUTH_TOKEN):
                return self._send(403, {'error': 'forbidden'})
        wake_mac = obj.get('wake_mac'); wake_token = obj.get('wake_token')
        if isinstance(wake_mac, str) and MAC_RE.fullmatch(wake_mac) and isinstance(wake_token, str) and WAKE_RE.fullmatch(wake_token):
            with LOCK:
                WAKE[code] = (wake_mac.replace('-', ':').upper(), wake_token)
                _save_wake()
        seen = time.time()
        with LOCK:
            ENTRIES[code] = (address, port, address6, port6, time.monotonic())
            DEVICES[code] = {
                'name': name, 'address': address, 'port': port, 'address6': address6,
                'port6': port6, 'last_seen': seen,
            }
            if len(DEVICES) > 512:
                keep = sorted(DEVICES.items(), key=lambda kv: kv[1].get('last_seen', 0), reverse=True)[:512]
                DEVICES.clear(); DEVICES.update(dict(keep))
            # lazy expiry
            if len(ENTRIES) > 512:
                now = time.monotonic()
                for k in [k for k, v in ENTRIES.items() if now - v[4] > TTL]:
                    ENTRIES.pop(k, None)
        _save_devices()
        return self._send(200, {'ok': True})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=9081)
    ap.add_argument('--auth-file', default='')
    ap.add_argument('--relay-auth-file', default=os.environ.get('RTC_RELAY_AUTH_FILE', ''))
    ap.add_argument('--devices-file', default='')
    args = ap.parse_args()
    global AUTH_TOKEN, RELAY_AUTH_FILE, DEVICES_FILE
    DEVICES_FILE = args.devices_file
    if args.relay_auth_file:
        RELAY_AUTH_FILE = args.relay_auth_file
    af = args.auth_file or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'directory-auth.txt')
    try:
        if os.path.isfile(af):
            AUTH_TOKEN = open(af, encoding='utf-8').read().strip()
    except OSError:
        AUTH_TOKEN = ''
    _load_wake()
    _load_devices()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    try:
        folder = os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'), 'yuankong')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'directory.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S') + ' listen %s:%d\n' % (args.host, args.port))
    except OSError:
        pass
    srv.serve_forever()


if __name__ == '__main__':
    main()
