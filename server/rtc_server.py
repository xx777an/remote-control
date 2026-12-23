"""Standalone yuankong server supervisor + /rtc-config endpoint.

Runs three services from one Python runtime:
  * rtc_directory.py  (127.0.0.1:directory_port)  /rtc-dir
  * rtc_relay.py      (0.0.0.0:relay_port)       TCP/UDP relay
  * rtc_account.py    (127.0.0.1:account_port)   /rtc-account
and a small HTTP /rtc-config endpoint on config_port that returns the
per-deployment endpoints, tokens and gateway certificate to clients that
present the deployment access token (X-Rtc-Token).

Public HTTPS is expected to be terminated by a reverse proxy (Caddy/Nginx):
  /rtc-config   -> 127.0.0.1:9085
  /rtc-dir/*    -> 127.0.0.1:9082
  /rtc-account/*-> 127.0.0.1:9084
and the public relay port (e.g. 9450) forwarded to relay_port (9083).
"""
import argparse
import hmac
import http.client
import json
import os
import signal
import ssl
import subprocess
import sys
import threading
import time
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def log(message):
    print('%s %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), message), flush=True)


def find_script(name, candidates):
    for base in candidates:
        p = Path(base) / name
        if p.is_file():
            return p
    raise SystemExit('server script not found: ' + name)


def load_config(path):
    cfg = json.loads(Path(path).read_text(encoding='utf-8'))
    if int(cfg.get('protocol', 1)) != 1:
        raise SystemExit('unsupported server config protocol')
    return cfg


def read_text(path):
    return Path(path).read_text(encoding='utf-8')


class ConfigHandler(BaseHTTPRequestHandler):
    server_version = 'rtc-server/1'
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

    def _base_url(self, cfg):
        scheme = 'https' if getattr(self.server, 'use_ssl', False) else 'http'
        forwarded_proto = (self.headers.get('X-Forwarded-Proto') or '').strip().lower()
        if forwarded_proto in ('http', 'https'):
            scheme = forwarded_proto
        host = (self.headers.get('X-Forwarded-Host') or self.headers.get('Host') or '').strip()
        if not host or not re.fullmatch(r'[A-Za-z0-9.\-:\[\]]+', host):
            fallback = str(cfg.get('lan_url') or cfg.get('public_url') or '').rstrip('/')
            if fallback:
                return fallback
            port = int(cfg.get('config_port', 9085))
            return '%s://127.0.0.1:%d' % (scheme, port)
        return '%s://%s' % (scheme, host)

    def _relay_list(self, cfg):
        values = []
        for item in (cfg.get('relay_endpoints') or []):
            text = str(item).strip()
            if text and text not in values:
                values.append(text)
        if not values and cfg.get('relay_public'):
            values.append(str(cfg['relay_public']).strip())
        return values

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        cfg = getattr(self.server, 'cfg', {})
        if path == '/rtc-config/health':
            return self._send(200, {'ok': True})
        if path.startswith('/rtc-dir'):
            return self._proxy(int(cfg.get('directory_port', 9082)))
        if path.startswith('/rtc-account'):
            return self._proxy(int(cfg.get('account_port', 9084)))
        if path != '/rtc-config':
            return self._send(404, {'error': 'not found'})
        expected = str(cfg.get('access_token') or '')
        if expected:
            got = (self.headers.get('X-Rtc-Token') or '').strip()
            if not got or not hmac.compare_digest(got, expected):
                return self._send(401, {'error': 'unauthorized'})
        try:
            directory_token = read_text(cfg['directory_auth_file']).strip()
            relay_secret = read_text(cfg['relay_auth_file']).strip()
            cert = read_text(cfg['gateway_cert_file'])
            key = read_text(cfg['gateway_key_file'])
        except Exception as exc:
            log('config files missing: %r' % (exc,))
            return self._send(500, {'error': 'server configuration incomplete'})
        public_url = self._base_url(cfg)
        relay_list = self._relay_list(cfg)
        # Prefer a relay endpoint on the same address family / scope the client used.
        try:
            from urllib.parse import urlparse
            import ipaddress
            host = urlparse(public_url).hostname or ''
            want_private = ipaddress.ip_address(host).is_private
            def relay_key(item):
                h = item.rsplit(':', 1)[0].strip('[]')
                try:
                    return 0 if ipaddress.ip_address(h).is_private == want_private else 1
                except ValueError:
                    return 1
            relay_list = sorted(relay_list, key=relay_key)
        except Exception:
            pass
        doc = {
            'protocol': 1,
            'name': str(cfg.get('name') or '远控服务端'),
            'base_url': public_url,
            'directory': public_url + '/rtc-dir',
            'account': public_url + '/rtc-account',
            'relay': relay_list,
            'gateway_fp': str(cfg.get('gateway_fp') or '').lower(),
            'gateway_cert': cert,
            'gateway_key': key,
            'directory_token': directory_token,
            'relay_secret': relay_secret,
            'server_fp': str(cfg.get('https_fp') or '').lower(),
        }
        if cfg.get('update_android'):
            doc['update_android'] = str(cfg['update_android']).rstrip('/')
        if cfg.get('update_windows'):
            doc['update_windows'] = str(cfg['update_windows']).rstrip('/')
        return self._send(200, doc)

    def _proxy(self, port):
        from urllib.parse import urlparse
        u = urlparse(self.path)
        target = u.path + (('?' + u.query) if u.query else '')
        n = int(self.headers.get('Content-Length', '0') or '0')
        body = self.rfile.read(n) if 0 < n <= 4 * 1024 * 1024 else b''
        headers = {}
        for k, v in self.headers.items():
            if k.lower() in ('host', 'connection', 'content-length', 'accept-encoding'):
                continue
            headers[k] = v
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
        try:
            conn.request(self.command, target, body=body if body else None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            ctype = resp.getheader('Content-Type') or 'application/json; charset=utf-8'
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass
        except Exception:
            self._send(502, {'error': 'backend unavailable'})
        finally:
            conn.close()

    def do_POST(self):
        cfg = getattr(self.server, 'cfg', {})
        if self.path.split('?', 1)[0].startswith('/rtc-dir'):
            return self._proxy(int(cfg.get('directory_port', 9082)))
        if self.path.split('?', 1)[0].startswith('/rtc-account'):
            return self._proxy(int(cfg.get('account_port', 9084)))
        return self._send(404, {'error': 'not found'})


class AdminHandler(BaseHTTPRequestHandler):
    """Local-only server admin UI (bound to 127.0.0.1 by main())."""
    server_version = 'rtc-admin/1'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, data, content_type):
        if isinstance(data, str):
            data = data.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def _devices(self, cfg):
        try:
            conn = http.client.HTTPConnection('127.0.0.1', int(cfg.get('directory_port', 9082)), timeout=3)
            try:
                conn.request('GET', '/internal/devices')
                resp = conn.getresponse()
                body = resp.read()
                if resp.status == 200:
                    obj = json.loads(body.decode('utf-8'))
                    if isinstance(obj, dict) and isinstance(obj.get('devices'), list):
                        return obj['devices']
            finally:
                conn.close()
        except Exception:
            pass
        return []

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path == '/api/status':
            cfg = getattr(self.server, 'cfg', {})
            try:
                import show_access_token
                info = show_access_token.build_info(cfg)
            except Exception as exc:
                log('admin info failed: %r' % (exc,))
                return self._send(500, json.dumps({'error': 'admin unavailable'}), 'application/json; charset=utf-8')
            info['devices'] = self._devices(cfg)
            info['admin_port'] = int(cfg.get('admin_port') or 9096)
            return self._send(200, json.dumps(info, ensure_ascii=False), 'application/json; charset=utf-8')
        if path in ('/', '/index.html', '/admin'):
            try:
                html = (HERE / 'admin.html').read_text(encoding='utf-8')
            except OSError:
                return self._send(500, 'admin.html missing', 'text/plain; charset=utf-8')
            return self._send(200, html, 'text/html; charset=utf-8')
        if path == '/health':
            return self._send(200, json.dumps({'ok': True}), 'application/json; charset=utf-8')
        return self._send(404, json.dumps({'error': 'not found'}), 'application/json; charset=utf-8')


def run_children(cfg, cfg_path, app_root):
    scripts = [app_root, HERE, HERE.parent / 'tools', HERE.parent / 'spikes' / 'windows-client-lan']
    directory = find_script('rtc_directory.py', scripts)
    relay = find_script('rtc_relay.py', scripts)
    account = find_script('rtc_account.py', scripts)
    py = sys.executable
    internal = str(cfg.get('internal_host') or '127.0.0.1')
    listen = str(cfg.get('listen_host') or '0.0.0.0')
    specs = {
        'directory': [py, '-u', '-B', str(directory),
                      '--host', internal, '--port', str(int(cfg.get('directory_port', 9082))),
                      '--auth-file', str(cfg['directory_auth_file']),
                      '--relay-auth-file', str(cfg['relay_auth_file']),
                      '--devices-file', os.path.join(str(cfg.get('data_dir') or '.'), 'devices.json')],
        'relay': [py, '-u', '-B', str(relay),
                  '--host', listen, '--port', str(int(cfg.get('relay_port', 9083))),
                  '--auth-file', str(cfg['relay_auth_file'])],
        'account': [py, '-u', '-B', str(account),
                    '--host', internal, '--port', str(int(cfg.get('account_port', 9084))),
                    '--db', str(cfg.get('account_db') or os.path.join(cfg.get('data_dir', '.'), 'account.db'))],
    }
    procs = {}
    stopping = False

    def start(name):
        cwd = str(cfg.get('data_dir') or Path(cfg_path).parent)
        try:
            p = subprocess.Popen(specs[name], cwd=cwd)
            procs[name] = p
            log('started %s pid=%s' % (name, p.pid))
        except Exception as exc:
            log('failed to start %s: %r' % (name, exc))

    def stop_all():
        for name, p in list(procs.items()):
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        time.sleep(1)
        for name, p in list(procs.items()):
            if p.poll() is None:
                try:
                    p.kill()
                except Exception:
                    pass

    for name in specs:
        start(name)
    try:
        while not stopping:
            time.sleep(1)
            for name in list(specs):
                p = procs.get(name)
                if p is not None and p.poll() is not None:
                    log('%s exited code=%s; restarting in 2s' % (name, p.returncode))
                    time.sleep(2)
                    start(name)
    except KeyboardInterrupt:
        pass
    finally:
        stop_all()


def main():
    ap = argparse.ArgumentParser()
    default_cfg = r'C:\ProgramData\yuankong-server\server.json' if os.name == 'nt' else 'server.json'
    ap.add_argument('--config', default=os.environ.get('RTC_SERVER_CONFIG', default_cfg))
    ap.add_argument('--app-root', default=os.environ.get('RTC_SERVER_APP_ROOT', str(HERE)))
    args = ap.parse_args()
    cfg_path = Path(args.config)
    cfg = load_config(cfg_path)
    handler = ConfigHandler
    servers = []
    listen_host = str(cfg.get('listen_host') or '0.0.0.0')
    config_port = int(cfg.get('config_port', 9085))
    httpd = ThreadingHTTPServer((listen_host, config_port), handler)
    httpd.cfg = cfg  # type: ignore[attr-defined]
    httpd.use_ssl = False  # type: ignore[attr-defined]
    threading.Thread(target=httpd.serve_forever, name='rtc-config', daemon=True).start()
    servers.append(httpd)
    log('config endpoint listening on %s:%d (http)' % (httpd.server_address[0], httpd.server_address[1]))
    admin_port = int(cfg.get('admin_port') or 9096)
    try:
        admin = ThreadingHTTPServer(('127.0.0.1', admin_port), AdminHandler)
        admin.cfg = cfg  # type: ignore[attr-defined]
        admin.daemon_threads = True
        threading.Thread(target=admin.serve_forever, name='rtc-admin', daemon=True).start()
        servers.append(admin)
        log('admin UI listening on 127.0.0.1:%d' % admin_port)
    except Exception as exc:
        log('admin UI failed to start on 127.0.0.1:%d: %r' % (admin_port, exc))
    https_port = int(cfg.get('https_port') or 0)
    cert_file = str(cfg.get('https_cert_file') or '')
    key_file = str(cfg.get('https_key_file') or '')
    if https_port and cert_file and key_file and Path(cert_file).is_file() and Path(key_file).is_file():
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert_file, key_file)
            httpsd = ThreadingHTTPServer((listen_host, https_port), handler)
            httpsd.cfg = cfg  # type: ignore[attr-defined]
            httpsd.use_ssl = True  # type: ignore[attr-defined]
            httpsd.socket = ctx.wrap_socket(httpsd.socket, server_side=True)
            threading.Thread(target=httpsd.serve_forever, name='rtc-config-tls', daemon=True).start()
            servers.append(httpsd)
            log('config endpoint listening on %s:%d (https)' % (httpsd.server_address[0], httpsd.server_address[1]))
        except Exception as exc:
            log('https listener failed: %r' % (exc,))

    def upnp_keepalive():
        if not cfg.get('upnp_keepalive'):
            return
        try:
            sys.path.insert(0, str(Path(args.app_root)))
            import rtc_server_net
            local_ip = str(cfg.get('lan_ip') or rtc_server_net.lan_ipv4())
            while True:
                try:
                    rtc_server_net.ensure_upnp(local_ip, [
                        {'protocol': 'TCP', 'port': int(cfg.get('https_port') or 9443), 'internal_port': int(cfg.get('https_port') or 9443)},
                        {'protocol': 'TCP', 'port': int(cfg.get('relay_port') or 9450), 'internal_port': int(cfg.get('relay_port') or 9450)},
                        {'protocol': 'UDP', 'port': int(cfg.get('relay_port') or 9450), 'internal_port': int(cfg.get('relay_port') or 9450)},
                    ])
                except Exception:
                    pass
                time.sleep(300)
        except Exception:
            return
    if cfg.get('upnp_keepalive'):
        threading.Thread(target=upnp_keepalive, name='upnp-keepalive', daemon=True).start()

    def on_term(signum, frame):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, on_term)
    except Exception:
        pass
    try:
        run_children(cfg, cfg_path, Path(args.app_root))
    finally:
        for srv in servers:
            try:
                srv.shutdown()
            except Exception:
                pass
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
