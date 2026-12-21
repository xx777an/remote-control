"""Wake-on-LAN helpers shared by the gateway, directory and host backend."""
import os
import re
import socket
import struct
import uuid

TOKEN_RE = re.compile(r'^[0-9a-f]{64}$')
MAC_RE = re.compile(r'^[0-9A-Fa-f]{2}([:\-][0-9A-Fa-f]{2}){5}$')


def token_path():
    env = os.environ.get('RTC_WAKE_TOKEN_FILE')
    if env:
        return env
    folder = os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'), 'HermesRtc', 'android-gateway')
    return os.path.join(folder, 'wake.txt')


def wake_token():
    path = token_path()
    try:
        with open(path, encoding='ascii') as f:
            tok = f.read().strip()
        if TOKEN_RE.fullmatch(tok):
            return tok
    except OSError:
        pass
    import secrets
    tok = secrets.token_hex(32)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, tok.encode('ascii'))
        finally:
            os.close(fd)
        return tok
    except FileExistsError:
        with open(path, encoding='ascii') as f:
            old = f.read().strip()
        if TOKEN_RE.fullmatch(old):
            return old
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='ascii') as f:
            f.write(tok)
        os.replace(tmp, path)
        return tok


def local_mac():
    """Primary physical LAN NIC MAC, preferring a real 192.168.x adapter over virtual ones."""
    try:
        import ctypes as C
        from ctypes import wintypes as W

        class IP_ADDR_STRING(C.Structure):
            pass
        IP_ADDR_STRING._fields_ = [('Next', C.POINTER(IP_ADDR_STRING)), ('IpAddress', C.c_char * 16)]

        class IP_ADAPTER_INFO(C.Structure):
            pass
        IP_ADAPTER_INFO._fields_ = [
            ('Next', C.POINTER(IP_ADAPTER_INFO)), ('ComboIndex', W.DWORD),
            ('AdapterName', C.c_char * 260), ('Description', C.c_char * 132),
            ('AddressLength', C.c_uint), ('Address', C.c_ubyte * 8),
            ('Index', W.DWORD), ('Type', C.c_uint), ('DhcpEnabled', C.c_uint),
            ('CurrentIpAddress', C.c_void_p), ('IpAddressList', IP_ADDR_STRING),
            ('GatewayList', IP_ADDR_STRING), ('DhcpServer', IP_ADDR_STRING),
            ('HaveWlanConnection', W.BOOL), ('PrimaryWinsServer', IP_ADDR_STRING),
            ('SecondaryWinsServer', IP_ADDR_STRING)]
        iphlp = C.WinDLL('iphlpapi')
        size = W.ULONG(0)
        if iphlp.GetAdaptersInfo(None, C.byref(size)) == 0 or not size.value:
            return None
        buf = C.create_string_buffer(size.value)
        if iphlp.GetAdaptersInfo(C.cast(buf, C.POINTER(IP_ADAPTER_INFO)), C.byref(size)) != 0:
            return None
        best = None
        skip = ('hyper-v', 'virtual', 'bluetooth', 'loopback', 'wan miniport', 'tap', 'tailscale',
                'wireguard', 'zerotier', 'vmware', 'virtualbox', 'pseudo')
        p = C.cast(buf, C.POINTER(IP_ADAPTER_INFO))
        while p:
            a = p.contents
            if a.AddressLength == 6 and not (a.Address[0] & 1):
                ip = a.IpAddressList.IpAddress.decode('ascii', 'ignore').strip()
                desc = a.Description.decode('utf-8', 'ignore').lower()
                mac = ':'.join('%02X' % a.Address[i] for i in range(6))
                if ip and not ip.startswith(('0.', '127.', '169.254.')):
                    score = 0
                    if any(x in desc for x in skip):
                        score -= 10
                    if ip.startswith('192.168.'):
                        score += 3
                    elif ip.startswith('10.'):
                        score += 2
                    if best is None or score > best[0]:
                        best = (score, mac)
            p = a.Next
        if best is not None:
            return best[1]
    except Exception:
        pass
    try:
        node = uuid.getnode()
    except Exception:
        return None
    if not node or (node >> 40) & 1:
        return None
    return ':'.join('%02X' % ((node >> (8 * i)) & 0xff) for i in range(5, -1, -1))


def normalize_mac(value):
    if not isinstance(value, str) or not MAC_RE.fullmatch(value):
        return None
    return value.replace('-', ':').upper()


def magic_packet(mac):
    norm = normalize_mac(mac)
    if not norm:
        raise ValueError('bad mac')
    raw = bytes(int(x, 16) for x in norm.split(':'))
    return b'\xff' * 6 + raw * 16


def broadcast_targets():
    out = ['255.255.255.255']
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith('127.') or ip.startswith('169.254.'):
                continue
            parts = ip.split('.')
            if len(parts) == 4:
                b = '.'.join(parts[:3]) + '.255'
                if b not in out:
                    out.append(b)
    except OSError:
        pass
    return out


def send_magic(mac, ports=(9, 7)):
    packet = magic_packet(mac)
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in broadcast_targets():
            for port in ports:
                try:
                    sock.sendto(packet, (target, int(port)))
                    sent += 1
                except OSError:
                    pass
    return sent
