"""Server profile loader/client for yuankong.

A client profile is a small JSON file (ProgramData\\yuankong\\server.json on
Windows).  It stores the server base URL, optional access token, and the last
successfully fetched /rtc-config document.  When no profile is configured the
client is LAN-only: no directory, relay, or account endpoints are used.

The module is deliberately dependency-free so both the bundled Windows Python
runtime and the standalone server package can use it.
"""
import json
import os
import ssl
import tempfile
import time
import urllib.error
import urllib.request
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


def normalize_url(value):
    value = (value or '').strip().rstrip('/')
    if not value:
        return ''
    if '://' not in value:
        import ipaddress
        host = value.split('/', 1)[0]
        if host.startswith('['):
            host = host[1:].split(']', 1)[0]
        elif host.count(':') == 1:
            host = host.rsplit(':', 1)[0]
        lan = host.lower() in ('localhost',) or host.lower().endswith('.local')
        if not lan:
            try:
                ip = ipaddress.ip_address(host)
                lan = ip.is_private and not ip.is_loopback or ip.is_loopback
            except ValueError:
                lan = False
        value = ('http://' if lan else 'https://') + value
    if not (value.startswith('http://') or value.startswith('https://')):
        raise ValueError('服务器地址必须以 http:// 或 https:// 开头')
    return value


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_config(server_url, token='', timeout=8.0):
    """Fetch and validate /rtc-config from a custom server."""
    base = normalize_url(server_url)
    if not base:
        raise ValueError('请填写服务器地址')
    url = base + '/rtc-config'
    req = urllib.request.Request(url, headers={'Accept': 'application/json'})
    if token:
        req.add_header('X-Rtc-Token', token)
    ctx = None
    if base.startswith('https://'):
        ctx = ssl.create_default_context()
    try:
        with _opener().open(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError('服务器拒绝了访问令牌') from exc
        raise RuntimeError('服务器返回 HTTP %d' % exc.code) from exc
    except Exception as exc:
        raise RuntimeError('连接服务器失败：%s' % exc) from exc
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
    if out['gateway_fp'] and not __import__('re').fullmatch(r'[0-9a-f]{64}', out['gateway_fp']):
        raise RuntimeError('服务器网关证书指纹格式无效')
    return out


def save_profile(server_url, token, config, data_dir=None):
    path = config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        'version': 1,
        'url': normalize_url(server_url),
        'token': token or '',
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
