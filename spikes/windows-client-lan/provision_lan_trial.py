"""Offline operator utility for the isolated S9.1 Windows LAN trial.

Requires cryptography (>=42) and pywin32. Run with --help for the four
local steps. Keep the CA offline; exchange only CSR and release files.
Verify each CSR SHA-256 with its operator and convey the release SHA-256
through a trusted channel, not alongside an untrusted copy of the release.
Use operator-owned local directories whose parents are not writable by
untrusted accounts. Never send an entire pending directory to the signer.
"""

import argparse
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import shutil
import stat
import warnings

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import pywintypes
import win32api
import win32con as wc
import win32file
import win32security as ws

from lan_backend import CHANNELS, address, check, fields, port, unique

IDENTITY = ('code', 'server_name', 'listen', 'channels', 'csr_sha256')
RELEASE_DOMAIN = b'S9.1 LAN trial release v1\0'
SMALL_FILE = 16 * 1024
RELEASE_LIMIT = 512 * 1024
PURPOSES = (ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH)


def _directory(path, *, owned=False):
    path = Path(os.path.abspath(path))
    if len(path.drive) != 2 or win32file.GetDriveType(path.anchor) not in (wc.DRIVE_FIXED, wc.DRIVE_REMOVABLE):
        raise ValueError('expected a local Windows volume')
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('expected an ordinary directory, not a reparse point')
    if owned:
        if not win32api.GetVolumeInformation(path.anchor)[3] & wc.FILE_PERSISTENT_ACLS:
            raise ValueError('identity output requires a volume with persistent Windows ACLs')
        if _security(path, ws.OWNER_SECURITY_INFORMATION).GetSecurityDescriptorOwner() != _operator():
            raise ValueError('directory must be owned by the current operator')
    return path


def _operator():
    token = ws.OpenProcessToken(win32api.GetCurrentProcess(), wc.TOKEN_QUERY)
    try:
        return ws.GetTokenInformation(token, ws.TokenUser)[0]
    finally:
        token.Close()


def _security(path, flags):
    return ws.GetNamedSecurityInfo(str(path), ws.SE_FILE_OBJECT, flags)


def _private_attributes(directory=False):
    who = ws.ConvertSidToStringSid(_operator())
    if who == 'S-1-5-18':
        raise ValueError('run as the operator account, not LocalSystem')
    flags = 'OICI' if directory else ''
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = ws.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f'O:{who}D:P(A;{flags};FA;;;{who})(A;{flags};FA;;;SY)', ws.SDDL_REVISION_1)
    return sa


def _require_private(path):
    sd = _security(path, ws.OWNER_SECURITY_INFORMATION | ws.DACL_SECURITY_INFORMATION)
    owner, acl = sd.GetSecurityDescriptorOwner(), sd.GetSecurityDescriptorDacl()
    expected = {ws.ConvertSidToStringSid(owner), 'S-1-5-18'}
    if (owner != _operator() or not sd.GetSecurityDescriptorControl()[0] & ws.SE_DACL_PROTECTED
            or acl is None or acl.GetAceCount() != 2):
        raise ValueError('expected a private owner/SYSTEM ACL')
    aces = (acl.GetAce(i) for i in range(2))
    if {ws.ConvertSidToStringSid(ace[2]) for ace in aces if ace[0][0] == ws.ACCESS_ALLOWED_ACE_TYPE} != expected:
        raise ValueError('expected a private owner/SYSTEM ACL')


def _write(path, data):
    # Set the ACL in the creation call; never write a secret then tighten it later.
    handle = win32file.CreateFile(str(path), wc.GENERIC_WRITE, 0, _private_attributes(),
                                  wc.CREATE_NEW, wc.FILE_ATTRIBUTE_NORMAL, None)
    try:
        status, count = win32file.WriteFile(handle, data)
        if status or count != len(data):
            raise OSError('incomplete file write')
        win32file.FlushFileBuffers(handle)
    finally:
        handle.Close()


def _read(path, limit=SMALL_FILE, *, private=False):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('expected an ordinary file')
    if private:
        _require_private(path)
    with path.open('rb') as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError('input file too large')
    return data


def _new_destination(path):
    path = Path(path)
    name = path.name
    if not name or name == '..' or name[-1] in ' .' or ':' in name:
        raise ValueError('invalid output name')
    target = _directory(path.parent, owned=True) / name
    try:
        target.lstat()
    except FileNotFoundError:
        return target
    raise FileExistsError(str(target))


@contextmanager
def _new_tree(target):
    target = _new_destination(target)
    stage = target.parent / ('.s91-' + secrets.token_hex(16))
    win32file.CreateDirectory(str(stage), _private_attributes(directory=True))
    try:
        yield stage
        # Windows rename is same-volume and fails when the target already exists.
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _sha_pin(value):
    return check(value, r'[0-9a-fA-F]{64}').lower()


def _code(value):
    return check(value, r'[0-9]{9}')


def _name(value):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def _key_pem(key, encryption):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)


def _pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


def _public(key):
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError('expected a P-256 public key')
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _passphrase(value):
    if not isinstance(value, bytes) or not 1 <= len(value) <= 1023:
        raise ValueError('CA passphrase must be nonempty bytes (up to 1023)')
    return value


def _cert(subject, issuer, key, now, expires, *, ca=False):
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key)
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(expires)
            .add_extension(x509.BasicConstraints(ca, 0 if ca else None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key), critical=False))


def create_ca(directory, passphrase):
    """Create a new offline signing directory with an encrypted key and public CA."""
    encryption = serialization.BestAvailableEncryption(_passphrase(passphrase))
    key = ec.generate_private_key(ec.SECP256R1())
    name = _name('S9.1 isolated LAN trial CA')
    now = datetime.now(timezone.utc)
    cert = (_cert(name, name, key.public_key(), now, now + timedelta(days=30), ca=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    with _new_tree(directory) as stage:
        _write(stage / 'ca.key', _key_pem(key, encryption))
        _write(stage / 'ca.pem', _pem(cert))


def create_request(directory, code):
    """Generate a fresh device key locally and return only its public CSR (PEM)."""
    code = _code(code)
    key = ec.generate_private_key(ec.SECP256R1())
    csr = _pem(x509.CertificateSigningRequestBuilder().subject_name(_name(code)).sign(key, hashes.SHA256()))
    with _new_tree(directory) as stage:
        _write(stage / 'device.key', _key_pem(key, serialization.NoEncryption()))
        _write(stage / 'code.txt', (code + chr(10)).encode('ascii'))
        _write(stage / 'request.csr', csr)
    return csr


def _server_san(name):
    name = check(name, r'[A-Za-z0-9.-]{1,253}')
    try:
        return x509.IPAddress(ipaddress.IPv4Address(name))
    except ipaddress.AddressValueError:
        for label in name.split('.'):
            check(label, r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?')
        return x509.DNSName(name)


def _inventory(rows, *, signed=False):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 65:
        raise ValueError('expected 2 to 65 inventory entries')
    codes, names, endpoints = set(), set(), set()
    for row in rows:
        item = fields(row, *IDENTITY, *(['cert'] if signed else []))
        code = _code(item.code)
        _server_san(item.server_name)
        name = item.server_name.lower()
        listen = fields(item.listen, 'address', 'port')
        endpoint = address(listen.address), port(listen.port)
        _sha_pin(item.csr_sha256)
        if item.channels is not None:
            channels = fields(item.channels, *CHANNELS)
            for channel in CHANNELS:
                port(getattr(channels, channel))
        if code in codes or name in names or endpoint in endpoints:
            raise ValueError('duplicate code, server name or listener in inventory')
        codes.add(code)
        names.add(name)
        endpoints.add(endpoint)
    return rows


def _current(cert, now):
    if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ValueError('certificate is not currently valid')


def _ca_public(ca, now):
    _current(ca, now)
    if not ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise ValueError('expected a CA certificate')
    key = ca.public_key()
    _public(key)
    ca.verify_directly_issued_by(ca)
    return key


def issue(ca_directory, passphrase, roster, csr_directory):
    """Validate a vetted roster and code-named public CSRs, and sign a public release."""
    rows = _inventory(roster)
    ca_directory = _directory(ca_directory, owned=True)
    _require_private(ca_directory)
    csr_directory = _directory(csr_directory)
    ca = x509.load_pem_x509_certificate(_read(ca_directory / 'ca.pem'))
    now = datetime.now(timezone.utc)
    key = serialization.load_pem_private_key(_read(ca_directory / 'ca.key', private=True), _passphrase(passphrase))
    if _public(key.public_key()) != _public(_ca_public(ca, now)):
        raise ValueError('CA key does not match CA certificate')
    expires = min(now + timedelta(days=7), ca.not_valid_after_utc)
    machines, seen_keys = [], set()
    for row in rows:
        code = row['code']
        raw = _read(csr_directory / (code + '.csr'))
        if not hmac.compare_digest(_digest(raw), _sha_pin(row['csr_sha256'])):
            raise ValueError(f'CSR digest mismatch for {code}')
        csr = x509.load_pem_x509_csr(raw)
        if not csr.is_signature_valid or csr.subject != _name(code):
            raise ValueError(f'invalid CSR signature or subject for {code}')
        public_key = csr.public_key()
        spki = _public(public_key)
        if spki in seen_keys or spki == _public(key.public_key()):
            raise ValueError('duplicate public key or CA key in CSR')
        seen_keys.add(spki)
        cert = (_cert(csr.subject, ca.subject, public_key, now, expires)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
                .add_extension(x509.SubjectAlternativeName([_server_san(row['server_name'])]), critical=False)
                .add_extension(x509.ExtendedKeyUsage(PURPOSES), critical=False)
                .sign(key, hashes.SHA256()))
        machines.append(dict(row, cert=_pem(cert).decode('ascii')))
    payload = dict(version=1, ca=_pem(ca).decode('ascii'), machines=machines)
    signature = key.sign(RELEASE_DOMAIN + _json(payload), ec.ECDSA(hashes.SHA256()))
    return _json(dict(payload=payload, signature=signature.hex()))


def _release(data, digest):
    if not isinstance(data, bytes) or len(data) > RELEASE_LIMIT:
        raise ValueError('invalid release size or type')
    if not hmac.compare_digest(_digest(data), _sha_pin(digest)):
        raise ValueError('release digest mismatch')
    envelope = fields(json.loads(data, object_pairs_hook=unique), 'payload', 'signature')
    payload = fields(envelope.payload, 'version', 'ca', 'machines')
    if type(payload.version) is not int or payload.version != 1:
        raise ValueError('unsupported release version')
    if not isinstance(payload.ca, str):
        raise ValueError('invalid release CA')
    ca = x509.load_pem_x509_certificate(payload.ca.encode('ascii'))
    now = datetime.now(timezone.utc)
    try:
        signature = bytes.fromhex(check(envelope.signature, r'[0-9a-f]{16,144}'))
        _ca_public(ca, now).verify(signature, RELEASE_DOMAIN + _json(envelope.payload), ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError, x509.ExtensionNotFound) as exc:
        raise ValueError('invalid release signature or CA') from exc
    rows = _inventory(payload.machines, signed=True)
    certs, seen_keys = {}, {_public(ca.public_key())}
    for row in rows:
        if not isinstance(row['cert'], str):
            raise ValueError('invalid leaf certificate')
        cert = x509.load_pem_x509_certificate(row['cert'].encode('ascii'))
        _current(cert, now)
        try:
            cert.verify_directly_issued_by(ca)
            if (cert.subject != _name(row['code'])
                    or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
                    or list(cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value) != [_server_san(row['server_name'])]
                    or set(cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) != set(PURPOSES)):
                raise ValueError('certificate does not match trial identity')
        except (InvalidSignature, x509.ExtensionNotFound) as exc:
            raise ValueError('invalid leaf certificate') from exc
        spki = _public(cert.public_key())
        if spki in seen_keys:
            raise ValueError('duplicate certificate key')
        seen_keys.add(spki)
        certs[row['code']] = cert
    return ca, rows, certs


def install(pending, app_directory, release, digest):
    """Install one local identity into a fresh device directory; never replace it."""
    target = _new_destination(Path(app_directory) / 'device')
    ca, rows, certs = _release(release, digest)
    pending = _directory(pending, owned=True)
    _require_private(pending)
    code = _code(_read(pending / 'code.txt').decode('ascii').strip())
    if code not in certs:
        raise ValueError('local code is not on the release roster')
    key = serialization.load_pem_private_key(_read(pending / 'device.key', private=True), None)
    if _public(key.public_key()) != _public(certs[code].public_key()):
        raise ValueError('release certificate does not match the local key')
    local = next(row for row in rows if row['code'] == code)
    peers = {row['code']: dict(row['listen'], server_name=row['server_name'],
                              pin=_digest(certs[row['code']].public_bytes(serialization.Encoding.DER)))
             for row in rows if row['code'] != code}
    config = dict(device_code=code, listen=local['listen'], channels=local['channels'], peers=peers,
                  tls=dict(ca='ca.pem', cert='device.pem', key='device.key'))
    with _new_tree(target) as stage:
        _write(stage / 'code.txt', (code + chr(10)).encode('ascii'))
        _write(stage / 'config.json', _json(config))
        _write(stage / 'ca.pem', _pem(ca))
        _write(stage / 'device.pem', _pem(certs[code]))
        _write(stage / 'device.key', _key_pem(key, serialization.NoEncryption()))


def _prompt(confirm=False):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        value = _passphrase(getpass.getpass('Offline CA passphrase: ').encode('utf-8'))
        if confirm and value != getpass.getpass('Confirm passphrase: ').encode('utf-8'):
            raise ValueError('passphrases do not match')
        return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    ca = sub.add_parser('init-ca', help='create an encrypted offline trial CA')
    ca.add_argument('ca_directory', type=Path)
    req = sub.add_parser('request', help='create a device key and local request.csr')
    req.add_argument('pending', type=Path)
    req.add_argument('code')
    sign = sub.add_parser('issue', help='sign a roster of vetted code-named CSR files')
    sign.add_argument('ca_directory', type=Path)
    sign.add_argument('roster', type=Path, help='JSON array: ' + ', '.join(IDENTITY))
    sign.add_argument('csr_directory', type=Path, help='public CSR files named <code>.csr')
    sign.add_argument('release', type=Path, help='new output path for the public release')
    apply = sub.add_parser('install', help='write a fresh device directory into a separate trial app directory')
    apply.add_argument('pending', type=Path)
    apply.add_argument('app_directory', type=Path)
    apply.add_argument('release', type=Path)
    apply.add_argument('release_sha256', help='digest received independently over a trusted channel')
    args = parser.parse_args()
    try:
        if args.command == 'init-ca':
            create_ca(args.ca_directory, _prompt(confirm=True))
        elif args.command == 'request':
            print(_digest(create_request(args.pending, args.code)))
        elif args.command == 'issue':
            output = _new_destination(args.release)
            roster = json.loads(_read(args.roster, RELEASE_LIMIT), object_pairs_hook=unique)
            data = issue(args.ca_directory, _prompt(), roster, args.csr_directory)
            _write(output, data)
            print(_digest(data))
        else:
            install(args.pending, args.app_directory, _read(args.release, RELEASE_LIMIT), args.release_sha256)
    except (ValueError, TypeError, OSError, EOFError, pywintypes.error, getpass.GetPassWarning) as exc:
        parser.exit(1, f'{parser.prog}: {exc}' + chr(10))


if __name__ == '__main__':
    main()
