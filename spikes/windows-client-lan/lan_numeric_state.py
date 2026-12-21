"""Private state for the nine-digit transport, separate from UI history."""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from hashlib import sha256
from hmac import compare_digest
import re

import pywintypes
import win32con as wc
import win32crypt
import win32file

from lan_auto_identity import attrs, operator, private_stage, read_or_publish, read_private, require_private, write_private

MOVEFILE_WRITE_THROUGH = 8  # winbase.h; not exposed by pywin32's win32con.


def valid_pin(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def valid_locator(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9]{9}', value) is not None


def registration_bytes(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 4096:
        raise ValueError('invalid encrypted registration data')
    try:
        raw = b64decode(value, validate=True)
    except Base64Error as exc:
        raise ValueError('invalid encrypted registration data') from exc
    if not raw or b64encode(raw).decode('ascii') != value:
        raise ValueError('invalid encrypted registration data')
    return raw


class NumericState:
    def __init__(self, identity_root, local_pin):
        if not valid_pin(local_pin):
            raise ValueError('invalid local identity')
        self.sid = operator(allow_system=True)
        self.root = identity_root / ('numeric-v1-' + local_pin)
        self.entropy = b'rtc device9 registration 1:' + bytes.fromhex(local_pin)
        require_private(identity_root, self.sid, directory=True)
        try:
            win32file.CreateDirectory(str(self.root), attrs(self.sid, directory=True))
        except pywintypes.error as exc:
            if exc.winerror != 183:  # ERROR_ALREADY_EXISTS
                raise
        require_private(self.root, self.sid, directory=True)

    @property
    def budget_path(self):
        return self.root / 'admission-budget.json'

    def _pin_path(self, locator):
        if not valid_locator(locator):
            raise ValueError('invalid locator')
        return self.root / ('peer-' + locator + '.pin')

    @staticmethod
    def _checked_pin(raw):
        if len(raw) != 32:
            raise ValueError('invalid stored peer identity')
        return raw.hex()

    def expected(self, locator):
        try:
            return self._checked_pin(read_private(self._pin_path(locator), self.sid))
        except FileNotFoundError:
            return None

    def bind_success(self, locator, peer_pin):
        """Only call after successful verified open; never replace a competing key."""
        if not valid_pin(peer_pin):
            raise ValueError('invalid peer identity')
        raw = read_or_publish(self._pin_path(locator), self.sid, lambda: bytes.fromhex(peer_pin))
        return compare_digest(self._checked_pin(raw), peer_pin)

    def _tag(self, password):
        if not isinstance(password, str) or not re.fullmatch(r'[0-9]{6}', password):
            raise ValueError('invalid local password')
        # The tag is encrypted with the record. It is never served as a verifier.
        return sha256(self.entropy + password.encode('ascii')).digest()

    def registration(self, password):
        tag = self._tag(password)
        try:
            protected = read_private(self.root / 'registration.dpapi', self.sid)
        except FileNotFoundError:
            return None
        _, clear = win32crypt.CryptUnprotectData(protected, self.entropy, None, None, 1)
        if not 34 <= len(clear) <= 32 + 3072 or clear[0] != 1:
            raise ValueError('invalid local registration record')
        if not compare_digest(tag, clear[1:33]):
            return None
        return b64encode(clear[33:]).decode('ascii')

    def save_registration(self, password, registration):
        tag, body = self._tag(password), registration_bytes(registration)
        protected = win32crypt.CryptProtectData(bytes([1]) + tag + body, None, self.entropy, None, None, 1)
        name = 'registration.dpapi'
        # One live broker is the only writer (exclusively holding its local budget lock).
        with private_stage(self.root, self.sid) as stage:
            temp = stage / name
            write_private(temp, protected, self.sid)
            win32file.MoveFileEx(str(temp), str(self.root / name), wc.MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)
