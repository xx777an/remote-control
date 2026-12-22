"""Server profile loader/client for yuankong.

A client profile is a small JSON file (ProgramData\\yuankong\\server.json on
Windows).  It stores the server base URL, optional access token, TLS
certificate fingerprint and the last successfully fetched /rtc-config document.
When no profile is configured the client is LAN-only: no directory, relay, or
account endpoints are used.

Supports server invite codes: yk1.<base64url(url)>.<base64url(token)>.<sha256-fp>
"""
import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import ssl
import tempfile
import time
import urllib.parse
from pathlib import Path

CONFIG_FILENAME = 'server.json'
DEFAULT_DATA_DIR = r'C:\ProgramData\yuankong' if os.name == 'nt' else str(Path.home() / '.config' / 'rtc')


def config_path(data_dir=None):
    env = os.environ.get('RTC_SERVER_CONFIG', '')
    if env:
        return Path(env)
    root = Path(data_dir or os.environ.get('RTC_DATA_DIR', DEFAULT_DATA_DIR))
    return root / CONFIG_FILENAME


def read_profile(data_dir=None):
    """Return the saved profile dict, or {} when not configured."""
    path = config_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return raw


def cached_config(data_dir=None):
    prof = read_profile(data_dir)
    cfg = prof.get('config')
    return cfg if isinstance(cfg, dict) else {}


def tls_fingerprint(data_dir=None):
    prof = read_profile(data_dir)
    return str(prof.get('tls_fp') or '').strip().lower()


def encode_invite(url, token, fingerprint=''):
    def enc(value):
        return base64.urlsafe_b64encode(str(value).encode('utf-8')).decode('ascii').rstrip('=')
    return 'yk1.%s.%s.%s' % (enc(url), enc(token), (fingerprint or '').lower())


def parse_invite(value):
    """Parse a yk1 invite code; return None when the text is not an invite."""
    text = (value or '').strip()
    if not text.startswith('yk1.'):
        return None
    parts = text.split('.')
    if len(parts) != 4:
        raise ValueError('邀请码格式无效')
    def dec(part):
        raw = part + '=' * (-len(part) % 4)
        return base64.urlsafe_b64decode(raw.encode('ascii')).decode('utf-8')
    try:
        url = dec(parts[1]).strip()
        token = dec(parts[2]).strip()
    except Exception as exc:
        raise ValueError('邀请码格式无效') from exc
    fp = parts[3].strip().lower()
    if not url.startswith(('http://', 'https://')):
        raise ValueError('邀请码中的服务器地址无效')
    if fp and not re.fullmatch(r'[0-9a-f]{64}', fp):
        raise ValueError('邀请码中的证书指纹无效')
    return {'url': url, 'token': token, 'fingerprint': fp}


def normalize_url(value):
    value = (value or '').strip().rstrip('/')
    if not value:
        return ''
    if '://' not in value:
        host = value.split('/', 1)[0]
        if host.startswith('['):
            host = host[1:].split(']', 1)[0]
        elif host.count(':') == 1:
            host = host.rsplit(':', 1)[0]
        lan = host.lower() in ('localhost',) or host.lower().endswith('.local')
        if not lan:
            try:
                ip = ipaddress.ip_address(host)
                lan = ip.is_private or ip.is_loopback
            except ValueError:
                lan = False
        value = ('http://' if lan else 'https://') + value
    if not (value.startswith('http://') or value.startswith('https://')):
        raise ValueError('服务器地址必须以 http:// 或 https:// 开头')
    return value


def _http_request(url, method='GET', headers=None, body=None, timeout=8.0, fingerprint='', max_bytes=1024 * 1024):
    """HTTP(S) request bypassing system proxies with optional certificate pinning."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('服务器地址无效')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    path = parsed.path or '/'
    if parsed.query:
        path += '?' + parsed.query
    headers = dict(headers or {})
    if body is not None and 'Content-Type' not in headers:
        headers['Content-Type'] = 'application/json'
    fp = (fingerprint or '').strip().lower()
    if parsed.scheme == 'https':
        if fp:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            conn = http.client.HTTPSConnection(parsed.hostname, port, timeout=timeout, context=ctx)
            conn.connect()
            der = conn.sock.getpeercert(binary_form=True) or b''
            got = hashlib.sha256(der).hexdigest()
            if not hmac.compare_digest(got, fp):
                try:
                    conn.close()
                except Exception:
                    pass
                raise RuntimeError('服务器证书指纹不匹配')
        else:
            conn = http.client.HTTPSConnection(parsed.hostname, port, timeout=timeout,
                                               context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(parsed.hostname, port, timeout=timeout)
    try:
        data = None
        if body is not None:
            data = body.encode('utf-8') if isinstance(body, str) else body
            headers['Content-Length'] = str(len(data))
        headers.setdefault('Accept', '*/*')
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(max_bytes)
        return resp.status, raw
    finally:
        try:
            conn.close()
        except Exception:
            pass


def http_json(url, method='GET', headers=None, payload=None, timeout=8.0, fingerprint=''):
    body = None
    if payload is not None:
        body = json.dumps(payload).encode('utf-8')
    status, raw = _http_request(url, method=method, headers=headers, body=body, timeout=timeout, fingerprint=fingerprint)
    if status >= 400:
        raise RuntimeError('HTTP %d' % status)
    return json.loads(raw.decode('utf-8'))


def fetch_config(server_url, token='', timeout=8.0, fingerprint=''):
    """Fetch and validate /rtc-config from a custom server."""
    base = normalize_url(server_url)
    if not base:
        raise ValueError('请填写服务器地址')
    url = base + '/rtc-config'
    headers = {'Accept': 'application/json'}
    if token:
        headers['X-Rtc-Token'] = token
    try:
        status, raw = _http_request(url, headers=headers, timeout=timeout, fingerprint=fingerprint,
                                    max_bytes=256 * 1024)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError('连接服务器失败：%s' % exc) from exc
    if status in (401, 403):
        raise RuntimeError('服务器拒绝了访问令牌')
    if status != 200:
        raise RuntimeError('服务器返回 HTTP %d' % status)
    try:
        doc = json.loads(raw.decode('utf-8'))
    except Exception as exc:
        raise RuntimeError('服务器返回的配置无法解析') from exc
    if not isinstance(doc, dict) or int(doc.get('protocol', 0)) != 1:
        raise RuntimeError('服务器配置协议不受支持')
    directory = str(doc.get('directory') or '').strip().rstrip('/')
    if not directory:
        directory = base + '/rtc-dir'
    if not (directory.startswith('https://') or directory.startswith('http://')):
        raise RuntimeError('服务器目录地址无效')
    account = str(doc.get('account') or '').strip().rstrip('/')
    if not account:
        account = base + '/rtc-account'
    relay = []
    for item in doc.get('relay') or []:
        if isinstance(item, str) and item.strip():
            relay.append(item.strip())
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            relay.append('%s:%s' % (item[0], item[1]))
    if not relay and doc.get('relay_host'):
        relay = ['%s:%s' % (doc['relay_host'], int(doc.get('relay_port', 9450)))]
    out = dict(doc)
    out['protocol'] = 1
    out['base_url'] = base
    out['directory'] = directory
    out['account'] = account
    out['relay'] = relay
    out['gateway_fp'] = str(doc.get('gateway_fp') or '').lower()
    out['update_android'] = str(doc.get('update_android') or '').rstrip('/')
    out['update_windows'] = str(doc.get('update_windows') or '').rstrip('/')
    if out['gateway_fp'] and not re.fullmatch(r'[0-9a-f]{64}', out['gateway_fp']):
        raise RuntimeError('服务器网关证书指纹格式无效')
    fp_used = (fingerprint or '').strip().lower()
    if fp_used:
        out['server_fp'] = fp_used
    return out


def save_profile(server_url, token, config, data_dir=None, fingerprint=''):
    path = config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        'version': 1,
        'url': normalize_url(server_url),
        'token': token or '',
        'tls_fp': (fingerprint or '').strip().lower(),
        'updated': int(time.time()),
        'config': config,
    }
    blob = json.dumps(profile, ensure_ascii=False, indent=1).encode('utf-8')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix='.server-', suffix='.json', delete=False) as f:
            tmp = f.name
            f.write(blob)
        os.replace(tmp, str(path))
        tmp = None
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return path


def clear_profile(data_dir=None):
    path = config_path(data_dir)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return path
