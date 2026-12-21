"""Self-certifying Ed25519 identities for the opt-in LAN TLS transport."""
import base64
from datetime import datetime, timezone
from hashlib import sha256
from hmac import compare_digest
import re
import secrets
import ssl

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ALPN = 'rtc-lan-auto/2'
CHALLENGE, PROOF, IDENTIFIED = b'RCL2N', b'RCL2S', b'RCL2I'
DOMAIN = b'RemoteClientLanTrial/auto-client-proof/2' + bytes([0])
MAX_CERT = 4096


def device_code(digest):
    # First 128 bits; the final Base32 character has only three data bits.
    return base64.b32encode(digest[:16]).decode('ascii')[:26]


def valid_code(code):
    return isinstance(code, str) and re.fullmatch(r'[A-Z2-7]{25}[AEIMQUY4]', code) is not None


def valid_leaf(cert):
    key = cert.public_key()
    now = datetime.now(timezone.utc)
    if not isinstance(key, Ed25519PublicKey) or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ValueError('expected current Ed25519 identity')
    cert.verify_directly_issued_by(cert)
    return key


def read_material(path):
    with path.open('rb') as file:
        data = file.read(8193)
    if len(data) > 8192:
        raise ValueError('oversize identity file')
    return data


def contexts(cert, key):
    result = []
    for server in (False, True):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
        ctx.options |= ssl.OP_NO_TICKET
        ctx.set_alpn_protocols([ALPN])
        if server:
            ctx.num_tickets = 0
            ctx.load_cert_chain(str(cert), str(key), password=lambda: '')
        else:
            # There is no CA/name trust in auto mode. Identify the actual TLS
            # leaf before sending a proof. Do not load a client cert: a server
            # could otherwise solicit it before our application-level check.
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        result.append(ctx)
    return result


def transcript(nonce, server_pin, client_pin):
    return DOMAIN + nonce + server_pin + client_pin


class Identity:
    def __init__(self, code, cert_path, key_path):
        cert = x509.load_pem_x509_certificate(read_material(cert_path))
        try:
            key = serialization.load_pem_private_key(read_material(key_path), password=None)
            public = valid_leaf(cert)
        except (InvalidSignature, UnsupportedAlgorithm) as exc:
            raise ValueError('invalid local identity') from exc
        self.der = cert.public_bytes(serialization.Encoding.DER)
        self.pin = sha256(self.der).digest()
        if (not isinstance(key, Ed25519PrivateKey) or key.public_key().public_bytes_raw() != public.public_bytes_raw()
                or not valid_code(code) or device_code(self.pin) != code or len(self.der) > MAX_CERT):
            raise ValueError('local identity does not match configured device code')
        self.key = key
        self.contexts = contexts(cert_path, key_path)

    async def prove(self, reader, writer, code, expected_pin):
        tls = writer.get_extra_info('ssl_object')
        der = tls.getpeercert(binary_form=True)
        if tls.selected_alpn_protocol() != ALPN or not der or len(der) > MAX_CERT:
            raise ConnectionError('unexpected auto TLS peer')
        pin = sha256(der).digest()
        if (not compare_digest(device_code(pin), code)
                or (expected_pin is not None and not compare_digest(pin, expected_pin))):
            raise ConnectionError('unexpected auto TLS identity')
        try:
            valid_leaf(x509.load_der_x509_certificate(der))
        except (ValueError, InvalidSignature, UnsupportedAlgorithm) as exc:
            raise ConnectionError('invalid auto TLS identity') from exc
        if await reader.readexactly(len(CHALLENGE)) != CHALLENGE:
            raise ConnectionError('missing identity challenge')
        nonce = await reader.readexactly(32)
        signature = self.key.sign(transcript(nonce, pin, self.pin))
        writer.write(PROOF + len(self.der).to_bytes(2, 'big') + self.der + signature)
        await writer.drain()
        if await reader.readexactly(len(IDENTIFIED)) != IDENTIFIED:
            raise ConnectionError('client identity not accepted')
        return pin

    async def authenticate(self, reader, writer):
        if writer.get_extra_info('ssl_object').selected_alpn_protocol() != ALPN:
            raise ConnectionError('unexpected auto TLS protocol')
        nonce = secrets.token_bytes(32)
        writer.write(CHALLENGE + nonce)
        await writer.drain()
        if await reader.readexactly(len(PROOF)) != PROOF:
            raise ConnectionError('missing client identity proof')
        length = int.from_bytes(await reader.readexactly(2), 'big')
        if not 1 <= length <= MAX_CERT:
            raise ConnectionError('invalid client identity length')
        der = await reader.readexactly(length)
        signature = await reader.readexactly(64)
        pin = sha256(der).digest()
        try:
            key = valid_leaf(x509.load_der_x509_certificate(der))
            key.verify(signature, transcript(nonce, self.pin, pin))
        except (ValueError, InvalidSignature, UnsupportedAlgorithm) as exc:
            raise ConnectionError('invalid client identity proof') from exc
        writer.write(IDENTIFIED)
        await writer.drain()
        return pin, device_code(pin)
