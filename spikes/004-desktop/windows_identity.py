"""Windows prototype: P-256 client identity protected at rest by user-scoped DPAPI."""
import ctypes as C
import sqlite3
from contextlib import closing
from ctypes import wintypes as W

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class Blob(C.Structure):
    _fields_ = [('size', W.DWORD), ('data', C.c_void_p)]


def _dpapi(data, *, protect):
    if not isinstance(data, bytes) or not 1 <= len(data) <= 16384:
        raise OSError('invalid DPAPI record length')
    api = C.WinDLL('crypt32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    method = api.CryptProtectData if protect else api.CryptUnprotectData
    method.argtypes = [C.POINTER(Blob), W.LPCWSTR if protect else C.c_void_p,
                       C.POINTER(Blob), C.c_void_p, C.c_void_p, W.DWORD, C.POINTER(Blob)]
    method.restype = W.BOOL
    kernel.LocalFree.argtypes = [C.c_void_p]
    kernel.LocalFree.restype = C.c_void_p
    scratch = C.create_string_buffer(data)
    incoming, outgoing = Blob(len(data), C.addressof(scratch)), Blob()
    try:
        if not method(C.byref(incoming), None, None, None, None, 1, C.byref(outgoing)):
            raise C.WinError(C.get_last_error())
        if not outgoing.data or not 1 <= outgoing.size <= 16384:
            raise OSError('unexpected DPAPI output size')
        return C.string_at(outgoing.data, outgoing.size)
    finally:
        C.memset(C.addressof(scratch), 0, C.sizeof(scratch))
        if outgoing.data:
            C.memset(outgoing.data, 0, outgoing.size)
            kernel.LocalFree(outgoing.data)


class WindowsIdentity:
    def __init__(self, path):
        with closing(sqlite3.connect(path, timeout=3)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS identity (slot INTEGER PRIMARY KEY '
                       'CHECK(slot=1), protected BLOB NOT NULL)')
            row = db.execute('SELECT protected FROM identity WHERE slot=1').fetchone()
            if row is None:
                key = ec.generate_private_key(ec.SECP256R1())
                der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption())
                db.execute('INSERT INTO identity VALUES (1, ?)', (_dpapi(der, protect=True),))
            else:
                der = _dpapi(row[0], protect=False)
                key = serialization.load_der_private_key(der, password=None)
                if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
                    raise ValueError('stored key is not a P-256 identity')
            self._key = key

    def public(self):
        return self._key.public_key().public_bytes(serialization.Encoding.DER,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, challenge):
        return self._key.sign(challenge, ec.ECDSA(hashes.SHA256()))
