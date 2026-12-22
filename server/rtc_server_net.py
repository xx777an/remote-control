"""Network discovery and automatic port mapping for the yuankong server.

Uses only the Python standard library so it works in the bundled server runtime:

  * detect the primary LAN IPv4 address
  * discover the public IPv4 via a small HTTP echo service
  * discover a UPnP IGD and map TCP/UDP ports to this machine
  * encode/decode the compact "yk1.<url>.<token>.<fingerprint>" invite code

CLI (used by install_server.ps1 and tests):
  python rtc_server_net.py --lan-ip 192.168.1.10 --https-port 9443 --relay-port 9450 --map --json
"""
import argparse
import base64
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

UPNP_ADDR = ('239.255.255.250', 1900)
PUBLIC_IP_URLS = (
    'http://api.ipify.org',
    'http://icanhazip.com',
    'http://ip.3322.net',
    'http://members.3322.org/dyndns/getip',
)


def lan_ipv4():
    """Best-effort primary IPv4 address used for outbound traffic."""
    for target in (('8.8.8.8', 80), ('192.168.1.1', 80)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(target)
            ip = s.getsockname()[0]
            if ip and not ip.startswith('127.') and not ip.startswith('169.254.'):
                return ip
        except OSError:
            pass
        finally:
            s.close()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = item[4][0]
            if ip and not ip.startswith('127.') and not ip.startswith('169.254.'):
                return ip
    except OSError:
        pass
    return ''


def _valid_ipv4(value):
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return ''
    return str(ip) if ip.version == 4 else ''


def _http_get_text(host, port, path, timeout=3.0, tls=False):
    cls = http.client.HTTPSConnection if tls else http.client.HTTPConnection
    conn = cls(host, port, timeout=timeout)
    try:
        conn.request('GET', path or '/', headers={'User-Agent': 'yuankong-server/1', 'Accept': '*/*'})
        resp = conn.getresponse()
        data = resp.read(65536)
        if resp.status != 200:
            raise OSError('http %d' % resp.status)
        return data.decode('utf-8', 'ignore')
    finally:
        conn.close()


def public_ip_http(timeout=2.0):
    for url in PUBLIC_IP_URLS:
        try:
            parsed = urllib.parse.urlparse(url)
            text = _http_get_text(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80),
                                  parsed.path or '/', timeout=timeout, tls=parsed.scheme == 'https')
            ip = _valid_ipv4(text.strip().splitlines()[0] if text.strip() else '')
            if ip:
                return ip
        except Exception:
            continue
    return ''


def _local_name(tag):
    return tag.rsplit('}', 1)[-1]


def _find_child(node, name):
    for child in list(node):
        if _local_name(child.tag) == name:
            return (child.text or '').strip()
    return ''


def _fetch_description(location, timeout=2.5):
    parsed = urllib.parse.urlparse(location)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return []
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    text = _http_get_text(parsed.hostname, port, parsed.path or '/', timeout=timeout, tls=parsed.scheme == 'https')
    root = ET.fromstring(text)
    services = []
    for node in root.iter():
        if _local_name(node.tag) != 'service':
            continue
        stype = _find_child(node, 'serviceType')
        curl = _find_child(node, 'controlURL')
        if ('WANIPConnection' in stype or 'WANPPPConnection' in stype) and curl:
            control = urllib.parse.urljoin(location, curl)
            base = '%s://%s' % (parsed.scheme, parsed.netloc)
            services.append({'location': location, 'service_type': stype, 'control_url': control,
                             'base_url': base, 'usn': ''})
    return services


def discover_igd(timeout=2.6):
    """Return the first UPnP WAN connection service found on the LAN, or None."""
    st_values = (
        'urn:schemas-upnp-org:device:InternetGatewayDevice:1',
        'urn:schemas-upnp-org:service:WANIPConnection:1',
        'urn:schemas-upnp-org:service:WANPPPConnection:1',
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.settimeout(0.35)
    locations = []
    try:
        sock.bind(('', 0))
        for st in st_values:
            msg = ('M-SEARCH * HTTP/1.1\r\nHOST: %s:%d\r\nMAN: "ssdp:discover"\r\nMX: 2\r\n'
                   'ST: %s\r\n\r\n' % (UPNP_ADDR[0], UPNP_ADDR[1], st)).encode('ascii')
            try:
                sock.sendto(msg, UPNP_ADDR)
            except OSError:
                pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, _addr = sock.recvfrom(8192)
            except socket.timeout:
                continue
            text = data.decode('iso-8859-1', 'ignore')
            m = re.search(r'(?im)^location:\s*(\S+)\s*$', text)
            if m and m.group(1) not in locations:
                locations.append(m.group(1))
    finally:
        sock.close()
    for location in locations:
        try:
            services = _fetch_description(location)
        except Exception:
            continue
        if services:
            return services[0]
    return None


def _soap(service, action, args=None, timeout=4.0):
    args = args or []
    parts = []
    for key, value in args:
        safe = (str(value).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))
        parts.append('<%s>%s</%s>' % (key, safe, key))
    body = ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            '<s:Body><u:%s xmlns:u="%s">%s</u:%s></s:Body></s:Envelope>'
            % (action, service['service_type'], ''.join(parts), action))
    parsed = urllib.parse.urlparse(service['control_url'])
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
    try:
        headers = {'Content-Type': 'text/xml; charset="utf-8"',
                   'SOAPAction': '"%s#%s"' % (service['service_type'], action),
                   'Content-Length': str(len(body.encode('utf-8')))}
        conn.request('POST', (parsed.path or '/') + (('?' + parsed.query) if parsed.query else ''),
                     body=body.encode('utf-8'), headers=headers)
        resp = conn.getresponse()
        text = resp.read(65536).decode('utf-8', 'ignore')
        if resp.status != 200:
            raise RuntimeError('UPnP %s failed HTTP %d' % (action, resp.status))
        return text
    finally:
        conn.close()


def _xml_value(text, tag):
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return ''
    for node in root.iter():
        if _local_name(node.tag) == tag:
            return (node.text or '').strip()
    return ''


def upnp_external_ip(service):
    text = _soap(service, 'GetExternalIPAddress')
    return _valid_ipv4(_xml_value(text, 'NewExternalIPAddress'))


def upnp_add_mapping(service, protocol, external_port, internal_ip, internal_port, description='yuankong'):
    _soap(service, 'AddPortMapping', [
        ('NewRemoteHost', ''),
        ('NewExternalPort', str(int(external_port))),
        ('NewProtocol', protocol.upper()),
        ('NewInternalPort', str(int(internal_port))),
        ('NewInternalClient', internal_ip),
        ('NewEnabled', '1'),
        ('NewPortMappingDescription', description),
        ('NewLeaseDuration', '0'),
    ])
    return True


def ensure_upnp(local_ip, mappings):
    """Discover an IGD, query the external IP and add the requested mappings.

    mappings: list of dicts {"protocol": "TCP"/"UDP", "port": int, "internal_port": int}
    Returns a JSON-serialisable status dict; never raises for network failures.
    """
    out = {'ok': False, 'external_ip': '', 'mapped': [], 'failed': [], 'error': ''}
    if not local_ip:
        out['error'] = 'no local ip'
        return out
    try:
        service = discover_igd()
    except Exception as exc:
        out['error'] = 'discovery: %s' % exc
        return out
    if not service:
        out['error'] = 'no UPnP IGD found'
        return out
    try:
        out['external_ip'] = upnp_external_ip(service)
    except Exception as exc:
        out['error'] = 'GetExternalIPAddress: %s' % exc
    for mapping in mappings:
        proto = str(mapping.get('protocol', 'TCP')).upper()
        port = int(mapping.get('port', 0))
        internal_port = int(mapping.get('internal_port', port))
        if proto not in ('TCP', 'UDP') or not 0 < port <= 65535 or not 0 < internal_port <= 65535:
            continue
        try:
            upnp_add_mapping(service, proto, port, local_ip, internal_port)
            out['mapped'].append('%s:%d' % (proto, port))
        except Exception as exc:
            out['failed'].append('%s:%d (%s)' % (proto, port, exc))
    out['ok'] = bool(out['external_ip']) and bool(out['mapped']) and not out['failed']
    if out['failed'] and not out['error']:
        out['error'] = '; '.join(out['failed'])
    return out


def encode_invite(url, token, fingerprint=''):
    def enc(value):
        return base64.urlsafe_b64encode(str(value).encode('utf-8')).decode('ascii').rstrip('=')
    return 'yk1.%s.%s.%s' % (enc(url), enc(token), (fingerprint or '').lower())


def parse_invite(value):
    text = (value or '').strip()
    if not text.startswith('yk1.'):
        return None
    parts = text.split('.')
    if len(parts) != 4:
        raise ValueError('邀请码格式无效')
    def dec(part):
        raw = part + '=' * (-len(part) % 4)
        return base64.urlsafe_b64decode(raw.encode('ascii')).decode('utf-8')
    url = dec(parts[1]).strip()
    token = dec(parts[2]).strip()
    fp = parts[3].strip().lower()
    if not url.startswith(('http://', 'https://')):
        raise ValueError('邀请码中的服务器地址无效')
    if fp and not re.fullmatch(r'[0-9a-f]{64}', fp):
        raise ValueError('邀请码中的证书指纹无效')
    return {'url': url, 'token': token, 'fingerprint': fp}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--lan-ip', default='')
    ap.add_argument('--public-ip', default='')
    ap.add_argument('--https-port', type=int, default=9443)
    ap.add_argument('--config-port', type=int, default=9085)
    ap.add_argument('--relay-port', type=int, default=9450)
    ap.add_argument('--map', action='store_true', help='try UPnP port mapping')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)

    lan = _valid_ipv4(args.lan_ip) or lan_ipv4()
    pub = _valid_ipv4(args.public_ip)
    source = 'argument' if pub else ''
    upnp = {'ok': False, 'external_ip': '', 'mapped': [], 'failed': [], 'error': 'not attempted'}
    cgnat = False
    if args.map and lan:
        upnp = ensure_upnp(lan, [
            {'protocol': 'TCP', 'port': args.https_port, 'internal_port': args.https_port},
            {'protocol': 'TCP', 'port': args.relay_port, 'internal_port': args.relay_port},
            {'protocol': 'UDP', 'port': args.relay_port, 'internal_port': args.relay_port},
        ])
        ext = _valid_ipv4(upnp.get('external_ip') or '')
        if ext:
            try:
                ip = ipaddress.ip_address(ext)
                if ip.is_private or ip.is_loopback or ip.is_link_local:
                    cgnat = True
                    upnp['ok'] = False
                    upnp['error'] = ('CGNAT/内网公网地址: ' + ext)
                    ext = ''
            except ValueError:
                ext = ''
        if not pub and ext:
            pub = ext
            source = 'upnp'
    if not pub:
        http_pub = public_ip_http()
        if http_pub:
            try:
                ip = ipaddress.ip_address(http_pub)
                if not (ip.is_private or ip.is_loopback or ip.is_link_local):
                    pub = http_pub
                    source = 'http'
            except ValueError:
                pass
    result = {
        'lan_ip': lan,
        'public_ip': pub,
        'public_source': source,
        'upnp': upnp if args.map else None,
        'mapped': bool(upnp.get('mapped')) if args.map else False,
        'nat_status': ('upnp' if (args.map and upnp.get('ok') and source == 'upnp') else
                       ('manual' if pub else ('cgnat' if cgnat else 'lan-only'))),
        'https_port': args.https_port,
        'config_port': args.config_port,
        'relay_port': args.relay_port,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        for key in ('lan_ip', 'public_ip', 'public_source', 'nat_status'):
            print('%s: %s' % (key, result[key]))
        if args.map and upnp.get('error'):
            print('upnp_error: %s' % upnp['error'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
