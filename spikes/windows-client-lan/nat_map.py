#!/usr/bin/env python3
"""Best-effort UPnP IGD / NAT-PMP port mapping helpers for yuankong RTC."""
import os
import socket
import struct
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET


def default_gateway():
    try:
        out = subprocess.check_output(['route', 'print', '-4'], text=True, errors='ignore', timeout=4)
        for line in out.splitlines():
            cols = line.split()
            if len(cols) >= 3 and cols[0] == '0.0.0.0' and cols[1] == '0.0.0.0':
                return cols[2]
    except Exception:
        pass
    return None


def natpmp_map(gateway, proto, internal_port, external_port, lifetime=3600, timeout=1.5):
    op = 1 if proto == 'udp' else 2
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        req = struct.pack('!BBHHHI', 0, op, 0, internal_port, external_port, lifetime)
        s.sendto(req, (gateway, 5351))
        data, _ = s.recvfrom(64)
        if len(data) < 16 or data[0] != 0 or data[1] != op + 128:
            return None
        result, epoch, iport, eport, life = struct.unpack('!HIHHI', data[2:16])
        if result != 0:
            return {'error': result}
        return {'proto': proto, 'internal': iport, 'external': eport, 'lifetime': life, 'method': 'natpmp'}
    except Exception:
        return None
    finally:
        s.close()


def _localname(tag):
    return tag.rsplit('}', 1)[-1]


def _url_root(url):
    from urllib.parse import urlsplit, urlunsplit
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, '/', '', ''))


def _fetch_xml(url, timeout=2.0):
    req = urllib.request.Request(url, headers={'User-Agent': 'yuankong-rtc/1'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return r.read()


def discover_upnp(timeout=2.0):
    msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
           'MAN: "ssdp:discover"\r\nMX: 1\r\n'
           'ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n').encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.3)
    locations = []
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.sendto(msg, ('239.255.255.250', 1900))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, _ = s.recvfrom(2048)
            except socket.timeout:
                continue
            for line in data.decode('utf-8', 'ignore').splitlines():
                if line.lower().startswith('location:'):
                    loc = line.split(':', 1)[1].strip()
                    if loc and loc not in locations:
                        locations.append(loc)
    finally:
        s.close()
    for loc in locations:
        try:
            root = ET.fromstring(_fetch_xml(loc))
            base = loc
            for dev in root.iter():
                if _localname(dev.tag) == 'URLBase' and dev.text:
                    base = dev.text.strip()
                    break
            for svc in root.iter():
                if _localname(svc.tag) != 'service':
                    continue
                stype = ctrl = None
                for child in svc:
                    if _localname(child.tag) == 'serviceType':
                        stype = (child.text or '').strip()
                    elif _localname(child.tag) == 'controlURL':
                        ctrl = (child.text or '').strip()
                if ctrl and stype and ('WANIPConnection' in stype or 'WANPPPConnection' in stype):
                    from urllib.parse import urljoin
                    return {'service': stype, 'control': urljoin(base, ctrl)}
        except Exception:
            continue
    return None


def _soap(service, control, action, args, timeout=2.5):
    body = ('<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:%s xmlns:u="%s">%s</u:%s></s:Body></s:Envelope>' %
            (action, service, ''.join('<%s>%s</%s>' % (k, v, k) for k, v in args.items()), action))
    req = urllib.request.Request(control, data=body.encode('utf-8'), headers={
        'Content-Type': 'text/xml; charset="utf-8"',
        'SOAPAction': '"%s#%s"' % (service, action)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def upnp_add(control, service, proto, external_port, internal_ip, internal_port,
             lifetime=3600, desc='yuankong-rtc'):
    args = [
        ('NewRemoteHost', ''),
        ('NewExternalPort', str(external_port)),
        ('NewProtocol', proto.upper()),
        ('NewInternalPort', str(internal_port)),
        ('NewInternalClient', internal_ip),
        ('NewEnabled', '1'),
        ('NewPortMappingDescription', desc),
        ('NewLeaseDuration', str(lifetime)),
    ]
    try:
        _soap(service, control, 'AddPortMapping', dict(args))
        return {'proto': proto, 'external': external_port, 'internal': internal_port, 'method': 'upnp'}
    except Exception as exc:
        return {'error': str(exc)}


def local_ip_toward(remote='8.8.8.8'):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote, 53))
        return s.getsockname()[0]
    except Exception:
        return '127.0.0.1'
    finally:
        s.close()


def ensure_mapping(ports, timeout=2.0):
    """ports: list of (proto, port). Returns list of results."""
    gw = default_gateway()
    results = []
    for proto, port in ports:
        r = natpmp_map(gw, proto, port, port, timeout=min(timeout, 1.5)) if gw else None
        if r and 'error' not in r:
            results.append(r)
    if len(results) == len(ports):
        return results
    igd = discover_upnp(timeout=timeout)
    if not igd:
        return results
    ip = local_ip_toward()
    for proto, port in ports:
        if any(x.get('proto') == proto and x.get('internal') == port for x in results):
            continue
        r = upnp_add(igd['control'], igd['service'], proto, port, ip, port)
        results.append(r)
    return results


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--map', action='append', default=[], help='proto:port e.g. udp:8861')
    ap.add_argument('--timeout', type=float, default=2.0)
    a = ap.parse_args()
    ports = []
    for item in a.map:
        pr, po = item.split(':', 1)
        ports.append((pr, int(po)))
    print(ensure_mapping(ports or [('udp', 8861), ('udp', 8862)], timeout=a.timeout))
