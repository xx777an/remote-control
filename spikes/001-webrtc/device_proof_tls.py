"""Disposable TLS credentials for the local device-proof integration fixture."""
import ssl
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address

from aiohttp import ClientSession, ClientTimeout, TCPConnector
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from yarl import URL


def fixture_tls(folder, *, address='127.0.0.1', client_folder=None):
    folder.mkdir()
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Remote Control Loopback Test CA')])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Remote Control Loopback Test')])

    def cert(subject, key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1)))

    ca_id = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (cert(ca_name, ca_key).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ca_id, critical=False)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    leaf = (cert(leaf_name, leaf_key).add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_id), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(address))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    cert_path, key_path = folder / 'leaf.pem', folder / 'leaf-key.pem'
    cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        server.load_cert_chain(certfile=cert_path, keyfile=key_path)
    finally:
        key_path.unlink()
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode('ascii')
    if client_folder is not None:
        (folder / 'ca.pem').write_text(ca_pem, encoding='ascii')
        client_folder.mkdir()
        client_key = ec.generate_private_key(ec.SECP256R1())
        client_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Disposable Remote Control Test Viewer')])
        client = (cert(client_name, client_key)
                  .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                  .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_id), critical=False)
                  .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
                  .sign(ca_key, hashes.SHA256()))
        (client_folder / 'cert.pem').write_bytes(client.public_bytes(serialization.Encoding.PEM))
        (client_folder / 'key.pem').write_bytes(client_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        server.load_verify_locations(cadata=ca_pem)
        server.verify_mode = ssl.CERT_REQUIRED
    return server, ca_pem


@asynccontextmanager
async def serve_proof_fixture(app, folder):
    tls, ca = fixture_tls(folder)
    server = TestServer(app, host='127.0.0.1', scheme='https')
    try:
        await server.start_server(ssl=tls)
        yield server.make_url('/'), ca
    finally:
        await server.close()


@asynccontextmanager
async def open_proof_client(url, ca_pem):
    url = URL(url)
    if (url.scheme != 'https' or not url.host or url.path != '/' or url.user is not None
            or url.query_string or url.fragment):
        raise ValueError('expected an HTTPS origin')
    trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    trust.minimum_version = ssl.TLSVersion.TLSv1_2
    trust.load_verify_locations(cadata=ca_pem)
    async with ClientSession(base_url=url, connector=TCPConnector(ssl=trust), trust_env=False,
                             timeout=ClientTimeout(total=5)) as client:
        yield client
