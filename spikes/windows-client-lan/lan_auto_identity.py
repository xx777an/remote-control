"""Create a Windows-user-local LAN identity before the WinForms client starts."""
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pywintypes
import win32api
import win32con as wc
import win32file
import win32security as ws

NETWORKS = tuple(map(IPv4Network, ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
FOLDER = 'RemoteClientLanTrial-identity-v2'
SYSTEM = 'S-1-5-18'
CERT = 'identity.pem'
KEY = 'identity.key'
NUMERIC_CODE = 'locator9.txt'
FILE_READ_ATTRIBUTES = 0x80  # winnt.h; not exposed by win32con.


def device_code(cert_der):
    return base64.b32encode(sha256(cert_der).digest()[:16]).rstrip(b'=').decode('ascii')


def operator(allow_system=False):
    token = ws.OpenProcessToken(win32api.GetCurrentProcess(), wc.TOKEN_QUERY)
    try:
        sid = ws.GetTokenInformation(token, ws.TokenUser)[0]
    finally:
        token.Close()
    result = ws.ConvertSidToStringSid(sid)
    if result == SYSTEM and not allow_system:
        raise ValueError('interactive Windows user required')
    return result


def attrs(sid, directory=False):
    a = pywintypes.SECURITY_ATTRIBUTES()
    flags = 'OICI' if directory else ''
    aces = f'(A;{flags};FA;;;SY)' if sid == SYSTEM else f'(A;{flags};FA;;;{sid})(A;{flags};FA;;;SY)'
    a.SECURITY_DESCRIPTOR = ws.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f'O:{sid}D:P{aces}', ws.SDDL_REVISION_1)
    return a


def require_local(path, directory):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('invalid identity storage path')


def require_private_handle(handle, sid, directory):
    if win32file.GetFileType(handle) != wc.FILE_TYPE_DISK:
        raise ValueError('invalid identity storage path')
    # FileAttributeTagInfo is sufficient and avoids pywin32's optional
    # win32timezone dependency when converting file timestamps.
    flags = win32file.GetFileInformationByHandleEx(handle, win32file.FileAttributeTagInfo)['FileAttributes']
    if (flags & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            bool(flags & wc.FILE_ATTRIBUTE_DIRECTORY) != directory):
        raise ValueError('invalid identity storage path')
    sd = ws.GetSecurityInfo(handle, ws.SE_FILE_OBJECT, ws.OWNER_SECURITY_INFORMATION | ws.DACL_SECURITY_INFORMATION)
    acl = sd.GetSecurityDescriptorDacl()
    expected = {SYSTEM} if sid == SYSTEM else {sid, SYSTEM}
    if (ws.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) != sid or
            not sd.GetSecurityDescriptorControl()[0] & ws.SE_DACL_PROTECTED or
            acl is None or acl.GetAceCount() != len(expected)):
        raise ValueError('identity must have an owner/SYSTEM-only ACL')
    aces = [acl.GetAce(i) for i in range(len(expected))]
    if ({ws.ConvertSidToStringSid(ace[2]) for ace in aces if ace[0][0] == ws.ACCESS_ALLOWED_ACE_TYPE} !=
            expected):
        raise ValueError('identity must have an owner/SYSTEM-only ACL')


@contextmanager
def private_handle(path, sid, *, directory=False, read=False):
    access = wc.GENERIC_READ if read else wc.READ_CONTROL | FILE_READ_ATTRIBUTES
    flags = win32file.FILE_FLAG_OPEN_REPARSE_POINT | wc.FILE_FLAG_BACKUP_SEMANTICS
    try:
        handle = win32file.CreateFile(str(path), access, wc.FILE_SHARE_READ, None, wc.OPEN_EXISTING, flags, None)
    except pywintypes.error as exc:
        if exc.winerror in (2, 3):  # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
            raise FileNotFoundError(exc.winerror, 'identity path missing', str(path)) from exc
        raise
    try:
        require_private_handle(handle, sid, directory)
        yield handle
    finally:
        handle.Close()


def require_private(path, sid, *, directory=False):
    with private_handle(path, sid, directory=directory):
        pass


def write_private(path, data, sid):
    f = win32file.CreateFile(str(path), wc.GENERIC_WRITE, 0, attrs(sid), wc.CREATE_NEW,
                             wc.FILE_ATTRIBUTE_NORMAL, None)
    try:
        if win32file.WriteFile(f, data) != (0, len(data)):
            raise OSError('incomplete identity write')
        win32file.FlushFileBuffers(f)
    finally:
        f.Close()


def read_private(path, sid):
    with private_handle(path, sid, read=True) as handle:
        size = win32file.GetFileSize(handle)
        if not 0 <= size <= 8192:
            raise ValueError('oversize identity file')
        if size == 0:
            return b''
        status, data = win32file.ReadFile(handle, size)
        if status != 0 or len(data) != size:
            raise OSError('incomplete identity read')
        return data


@contextmanager
def private_stage(parent, sid):
    stage = parent / ('.s91-identity-' + secrets.token_hex(16))
    win32file.CreateDirectory(str(stage), attrs(sid, directory=True))
    try:
        yield stage
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def provision(profile, root, sid):
    try:
        require_private(root, sid, directory=True)
        return
    except FileNotFoundError:
        pass
    with private_stage(profile, sid) as stage:
        key = Ed25519PrivateKey.generate()
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'RemoteClientLanTrial local identity')])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH,
                                                      x509.oid.ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
                .sign(key, algorithm=None))
        write_private(stage / CERT, cert.public_bytes(serialization.Encoding.PEM), sid)
        write_private(stage / KEY, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()), sid)
        try:
            stage.rename(root)  # Windows rename never replaces the first complete identity.
        except FileExistsError:
            pass
    require_private(root, sid, directory=True)


def read_or_publish(path, sid, generate):
    try:
        return read_private(path, sid)
    except FileNotFoundError:
        with private_stage(path.parent, sid) as stage:
            temp = stage / path.name
            write_private(temp, generate(), sid)
            try:
                # Publish once without replacing the winner or disrupting readers.
                os.link(temp, path)
            except FileExistsError:
                pass
        return read_private(path, sid)


def numeric_locator(root, sid):
    raw = read_or_publish(root / NUMERIC_CODE, sid,
                          lambda: f'{secrets.randbelow(10**9):09d}'.encode('ascii'))
    if not re.fullmatch(rb'[0-9]{9}', raw):
        raise ValueError('invalid saved locator')
    return raw.decode('ascii')


def configure(profile, listen_address, *, numeric=False, allow_system=False):
    ip = IPv4Address(listen_address)
    if not any(ip in net for net in NETWORKS) or ip.packed[-1] in (0, 255):
        raise ValueError('expected a private unicast IPv4 address')
    profile = Path(profile).absolute()
    if len(profile.drive) != 2 or win32file.GetDriveType(profile.anchor) != wc.DRIVE_FIXED or not (
            win32api.GetVolumeInformation(profile.anchor)[3] & wc.FILE_PERSISTENT_ACLS):
        raise ValueError('identity requires a local Windows volume with ACLs')
    for directory in (*reversed(profile.parents), profile):
        require_local(directory, True)
    sid = operator(allow_system=allow_system)
    root = profile / FOLDER
    provision(profile, root, sid)
    cert = x509.load_pem_x509_certificate(read_private(root / CERT, sid))
    key = serialization.load_pem_private_key(read_private(root / KEY, sid), password=None)
    if (not isinstance(key, Ed25519PrivateKey) or not isinstance(cert.public_key(), type(key.public_key())) or
            key.public_key().public_bytes_raw() != cert.public_key().public_bytes_raw()):
        raise ValueError('device key does not match certificate')
    cert.verify_directly_issued_by(cert)
    now = datetime.now(timezone.utc)
    if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ValueError('device identity is not currently valid')
    code = numeric_locator(root, sid) if numeric else device_code(cert.public_bytes(serialization.Encoding.DER))
    settings = dict(auto=True, device_code=code, listen=dict(address=str(ip), port=0),
                    tls=dict(cert=CERT, key=KEY), channels=None, peers={})
    if numeric:
        # Never allow the old self-certifying-code backend to consume this config.
        settings['numeric'] = True
    blob = json.dumps(settings, sort_keys=True, separators=(',', ':')).encode('ascii')
    prefix = 'listen9' if numeric else 'listen'
    path = root / f'{prefix}-{ip}.json'
    if read_or_publish(path, sid, lambda: blob) != blob:
        raise ValueError('device settings do not match the verified identity')
    return code, path


def main(argv):
    numeric = len(argv) == 3 and argv[2] == '--numeric'
    if len(argv) != 2 and not numeric:
        return 2
    try:
        code, path = configure(Path(argv[1]), argv[0], numeric=numeric)
    except (ValueError, OSError, pywintypes.error):
        return 2
    sys.stdout.reconfigure(encoding='utf-8')
    print(code)
    print(path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
