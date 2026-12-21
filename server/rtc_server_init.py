"""Initialize a standalone Hermes Remote server profile.

Creates:
  directory-auth.txt, relay-auth.txt  (per-server shared secrets)
  gateway-cert.pem, gateway-key.pem   (per-server Android gateway TLS pair)
  server.json                         (runtime configuration)

Usage:
  python server/rtc_server_init.py --data-dir C:\\ProgramData\\HermesRtcServer --public-url https://rtc.example.com:9444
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


def make_gateway_cert(out_dir: Path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, u'Hermes Remote Gateway')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption())
    (out_dir / 'gateway-cert.pem').write_bytes(cert_pem)
    (out_dir / 'gateway-key.pem').write_bytes(key_pem)
    fp = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    return fp, cert_pem, key_pem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data-dir', default=r'C:\ProgramData\HermesRtcServer')
    ap.add_argument('--public-url', required=True, help='客户端访问的 HTTPS 基址，例如 https://rtc.example.com:9444')
    ap.add_argument('--relay-public', default='', help='客户端访问的中继 host:port，例如 rtc.example.com:9450')
    ap.add_argument('--name', default='Hermes Remote Server')
    ap.add_argument('--access-token', default='')
    ap.add_argument('--directory-port', type=int, default=9082)
    ap.add_argument('--relay-port', type=int, default=9450)
    ap.add_argument('--account-port', type=int, default=9084)
    ap.add_argument('--config-port', type=int, default=9085)
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args()
    public_url = args.public_url.strip().rstrip('/')
    if not public_url.startswith(('https://', 'http://')):
        raise SystemExit('public-url 需要 http:// 或 https:// 前缀')
    relay_public = args.relay_public.strip()
    if not relay_public:
        from urllib.parse import urlparse
        host = urlparse(public_url).hostname or ''
        if not host:
            raise SystemExit('无法从 public-url 推导中继地址，请提供 --relay-public')
        relay_public = '%s:%d' % (host, args.relay_port)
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
    cfg = {
        'protocol': 1,
        'name': args.name,
        'public_url': public_url,
        'relay_public': relay_public,
        'access_token': access_token,
        'listen_host': '0.0.0.0',
        'internal_host': '127.0.0.1',
        'directory_port': args.directory_port,
        'relay_port': args.relay_port,
        'account_port': args.account_port,
        'config_port': args.config_port,
        'directory_auth_file': str(out / 'directory-auth.txt'),
        'relay_auth_file': str(out / 'relay-auth.txt'),
        'gateway_cert_file': str(out / 'gateway-cert.pem'),
        'gateway_key_file': str(out / 'gateway-key.pem'),
        'gateway_fp': fp,
        'account_db': str(out / 'account.db'),
        'data_dir': str(out),
    }
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')
    print('SERVER_INIT_OK')
    print('config:', cfg_path)
    print('public_url:', public_url)
    print('access_token:', access_token)
    print('relay_public:', relay_public)
    print('gateway_fp:', fp)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
