"""Client helper for the minimal RTC account/history sync service.

Encryption contract (must match Android implementation):
  key = PBKDF2-HMAC-SHA256(account_password, b"rtc-account-sync-v1|" + username, 200000, 32)
  blob = base64(nonce[12] || AES-256-GCM(key, nonce, device_password, aad=None) ciphertext+tag)
The server never receives the account password or the device password.
"""
import base64
import hashlib
import json
import os
import urllib.error
import urllib.request

PBKDF2_ITER = 200000
SYNC_PREFIX = 'rtc-account-sync-v1|'


def derive_key(username, password):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    salt = (SYNC_PREFIX + username).encode('utf-8')
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITER).derive(password.encode('utf-8'))


def encrypt_secret(key, plaintext):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode('utf-8'), None)
    return base64.b64encode(nonce + ct).decode('ascii')


def decrypt_secret(key, blob):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(blob)
    if len(raw) < 12 + 16:
        raise ValueError('blob too short')
    return AESGCM(key).decrypt(raw[:12], raw[12:], None).decode('utf-8')


class AccountClient:
    def __init__(self, base='', timeout=10):
        self.base = base.rstrip('/')
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.token = None

    def _request(self, method, path, body=None, token=True):
        if not self.base:
            raise RuntimeError('未配置服务器，无法使用账号功能')
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        if token and self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode('utf-8'))
            except Exception:
                detail = {}
            raise RuntimeError(detail.get('error') or ('HTTP %d' % exc.code)) from None

    def register(self, username, password):
        obj = self._request('POST', '/register', {'username': username, 'password': password}, token=False)
        self.token = obj['token']
        return obj

    def login(self, username, password):
        obj = self._request('POST', '/login', {'username': username, 'password': password}, token=False)
        self.token = obj['token']
        return obj

    def get_history(self):
        return self._request('GET', '/history').get('items', [])

    def put_history(self, items):
        return self._request('PUT', '/history', {'items': items}).get('items', [])

    def get_history_decrypted(self, username, password):
        key = derive_key(username, password)
        out = []
        for item in self.get_history():
            plain = None
            if item.get('secret_blob'):
                try:
                    plain = decrypt_secret(key, item['secret_blob'])
                except Exception:
                    plain = None
            out.append(dict(item, password=plain))
        return out
