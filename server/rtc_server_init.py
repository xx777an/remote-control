"""Initialize a standalone yuankong server profile.

Creates:
  directory-auth.txt, relay-auth.txt  (per-server shared secrets)
  gateway-cert.pem, gateway-key.pem   (per-server Android gateway TLS pair)
  server-cert.pem, server-key.pem     (self-signed HTTPS for /rtc-config, directory, account)
  server.json                         (runtime configuration)

Usage (installer):
  python server/rtc_server_init.py --data-dir C:\\ProgramData\\yuankong-server \\
      --lan-ip 192.168.1.10 --public-ip 203.0.113.10 --https-port 9443
"""
import argparse
import datetime
import hashlib
import ipaddress
import json
import os
import secrets
import sys
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
except Exception as exc:  # pragma: no cover
    raise SystemExit('需要 cryptography 库：%s' % exc)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import rtc_server_net as net  # noqa: E402


def _cert_pair(out_dir: Path, base_name: str, common_name: str, ip_list=(), dns_list=()):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (x509.CertificateBuilder()
               .subject_name(name).issuer_name(name)
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(days=1))
               .not_valid_after(now + datetime.timedelta(days=3650))
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.SubjectAlternativeName([
                   x509.DNSName(n) for n in dns_list if n
               ] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ip_list if ip]), critical=False))
    cert = builder.sign(key, hashes.SHA256())
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption())
    (out_dir / (base_name + '-cert.pem')).write_bytes(cert_pem)
    (out_dir / (base_name + '-key.pem')).write_bytes(key_pem)
    fp = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    return fp, cert_pem, key_pem


def make_gateway_cert(out_dir: Path):
    return _cert_pair(out_dir, 'gateway', u'yuankong Gateway', dns_list=['yuankong-gateway'])


def make_server_cert(out_dir: Path, lan_ip, public_ip, public_host=''):
    ips = ['127.0.0.1']
    dns = ['localhost']
    hosts = []
    for value in (lan_ip, public_ip):
        value = (value or '').strip()
        if not value:
            continue
        hosts.append(value)
        try:
            ip = ipaddress.ip_address(value)
            if str(ip) not in ips:
                ips.append(str(ip))
        except ValueError:
            if value not in dns:
                dns.append(value)
    if public_host and public_host not in hosts:
        try:
            ip = ipaddress.ip_address(public_host)
            if str(ip) not in ips:
                ips.append(str(ip))
        except ValueError:
            if public_host not in dns:
                dns.append(public_host)
    return _cert_pair(out_dir, 'server', u'yuankong server', ip_list=ips, dns_list=dns)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data-dir', default=r'C:\ProgramData\yuankong-server')
    ap.add_argument('--public-url', default='', help='可选：显式公网基址，例如 https://host:9443')
    ap.add_argument('--lan-ip', default='', help='局域网 IPv4；安装程序检测后传入')
    ap.add_argument('--public-ip', default='', help='公网 IPv4；安装程序检测后传入')
    ap.add_argument('--relay-public', default='', help='中继 host:port（可逗号分隔多个）')
    ap.add_argument('--name', default='远控服务端')
    ap.add_argument('--access-token', default='')
    ap.add_argument('--directory-port', type=int, default=9082)
    ap.add_argument('--relay-port', type=int, default=9450)
    ap.add_argument('--account-port', type=int, default=9084)
    ap.add_argument('--config-port', type=int, default=9085)
    ap.add_argument('--https-port', type=int, default=9443)
    ap.add_argument('--admin-port', type=int, default=9096, help='仅本机 127.0.0.1 的后台管理界面端口')
    ap.add_argument('--nat-status', default='manual')
    ap.add_argument('--upnp-keepalive', action='store_true')
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args()

    lan_ip = (args.lan_ip or '').strip()
    public_ip = (args.public_ip or '').strip()
    public_url = args.public_url.strip().rstrip('/')
    public_host = ''
    if public_url:
        if not public_url.startswith(('https://', 'http://')):
            raise SystemExit('public-url 需要 http:// 或 https:// 前缀')
        from urllib.parse import urlparse
        public_host = urlparse(public_url).hostname or ''
        if not public_host:
            raise SystemExit('public-url 缺少主机名')
        try:
            ip = ipaddress.ip_address(public_host)
            if not lan_ip and ip.is_private:
                lan_ip = str(ip)
            if not public_ip and not (ip.is_private or ip.is_loopback):
                public_ip = str(ip)
        except ValueError:
            pass
    if not lan_ip:
        lan_ip = net.lan_ipv4()
    if not public_url:
        if public_ip:
            public_url = 'https://%s:%d' % (public_ip, args.https_port)
        else:
            public_url = ''
    if not public_ip and public_url:
        from urllib.parse import urlparse
        public_host = urlparse(public_url).hostname or ''
    lan_url = 'http://%s:%d' % (lan_ip, args.config_port) if lan_ip else ''

    relay_list = []
    for item in args.relay_public.split(','):
        item = item.strip()
        if item and item not in relay_list:
            relay_list.append(item)
    if not relay_list:
        hosts = []
        if public_ip:
            hosts.append(public_ip)
        elif public_host:
            hosts.append(public_host)
        if lan_ip and lan_ip not in hosts:
            hosts.append(lan_ip)
        for host in hosts:
            item = '%s:%d' % (host, args.relay_port)
            if item not in relay_list:
                relay_list.append(item)
    if not relay_list and public_url:
        from urllib.parse import urlparse
        host = urlparse(public_url).hostname or ''
        if host:
            relay_list.append('%s:%d' % (host, args.relay_port))
    relay_public = relay_list[0] if relay_list else ''

    out = Path(args.data_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg_path = out / 'server.json'
    if cfg_path.exists() and not args.force:
        raise SystemExit('server.json 已存在；如要重新生成请加 --force')
    access_token = args.access_token.strip() or secrets.token_urlsafe(24)
    directory_token = secrets.token_hex(32)
    relay_secret = secrets.token_hex(32)
    (out / 'directory-auth.txt').write_text(directory_token, encoding='ascii')
    (out / 'relay-auth.txt').write_text(relay_secret, encoding='ascii')
    fp, cert_pem, key_pem = make_gateway_cert(out)
    https_fp, scert_pem, skey_pem = make_server_cert(out, lan_ip, public_ip, public_host)
    cfg = {
        'protocol': 1,
        'name': args.name,
        'lan_ip': lan_ip,
        'public_ip': public_ip,
        'lan_url': lan_url,
        'public_url': public_url,
        'relay_public': relay_public,
        'relay_endpoints': relay_list,
        'access_token': access_token,
        'listen_host': '0.0.0.0',
        'internal_host': '127.0.0.1',
        'directory_port': args.directory_port,
        'relay_port': args.relay_port,
        'account_port': args.account_port,
        'config_port': args.config_port,
        'https_port': args.https_port,
        'admin_port': args.admin_port,
        'https_cert_file': str(out / 'server-cert.pem'),
        'https_key_file': str(out / 'server-key.pem'),
        'https_fp': https_fp,
        'directory_auth_file': str(out / 'directory-auth.txt'),
        'relay_auth_file': str(out / 'relay-auth.txt'),
        'gateway_cert_file': str(out / 'gateway-cert.pem'),
        'gateway_key_file': str(out / 'gateway-key.pem'),
        'gateway_fp': fp,
        'account_db': str(out / 'account.db'),
        'data_dir': str(out),
        'nat_status': args.nat_status,
        'upnp_keepalive': bool(args.upnp_keepalive),
    }
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')
    print('SERVER_INIT_OK')
    print('config:', cfg_path)
    print('lan_url:', lan_url)
    print('public_url:', public_url)
    print('relay:', ','.join(relay_list))
    print('gateway_fp:', fp)
    print('https_fp:', https_fp)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
