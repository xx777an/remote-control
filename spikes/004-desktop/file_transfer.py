"""In-memory file-transfer fixture: staged writes, progress, cancel, no silent overwrite."""
import hashlib
import os
import re
from secrets import token_hex
from pathlib import Path

_NAME = re.compile(r'[^/\\\x00-\x1f<>:"|?*]{1,180}')
MAX_SIZE = 64 * 1024 * 1024 * 1024


def offer(path):
    path = Path(path)
    name = path.name
    if not _NAME.fullmatch(name) or name in ('.', '..'):
        raise ValueError('unsafe file name')
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return {'id': token_hex(8), 'name': name, 'size': path.stat().st_size, 'sha256': digest.hexdigest()}


class Receiver:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.events = []
        self.path = None
        self._part = None
        self._remaining = 0
        self._digest = None

    def accept(self, session, *, rename=False):
        try:
            name, size, ident, expected = session['name'], session['size'], session['id'], session['sha256']
        except (KeyError, TypeError):
            return 'rejected'
        if (not isinstance(name, str) or not _NAME.fullmatch(name) or name in ('.', '..')
                or not isinstance(size, int) or not 0 <= size <= MAX_SIZE
                or not isinstance(ident, str) or not re.fullmatch(r'[0-9a-f]{16}', ident)
                or not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected)):
            return 'rejected'
        target = self.folder / name
        if target.exists():
            if not rename:
                return 'conflict'
            target = self.folder / f'{Path(name).stem} (1){Path(name).suffix}'
            if target.exists():
                return 'conflict'
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = target
        self._part = self.folder / f'.{ident}.part'
        self._part.write_bytes(b'')
        self._remaining = size
        self._size = size
        self._expected = expected
        self._digest = hashlib.sha256()
        self.events = [('accepted', 0.0)]
        if size == 0:
            self.finish()
        return 'accepted'

    def write(self, data):
        if self._part is None or self._remaining <= 0:
            return False
        data = data[:self._remaining]
        with open(self._part, 'ab') as handle:
            handle.write(data)
        self._digest.update(data)
        self._remaining -= len(data)
        if self._remaining:
            self.events.append(('progress', self._fraction()))
        return True

    def _fraction(self):
        return 1 - self._remaining / self._size


    def finish(self):
        if self._part is None:
            return False
        if self._remaining:
            return False
        if self._digest.hexdigest() != self._expected:
            self._part.unlink(missing_ok=True)
            self._part = None
            self.events.append(('corrupt', 0.0))
            return False
        os.replace(self._part, self.path)
        self._part = None
        self.events.append(('complete', 1.0))
        return True

    def cancel(self):
        if self._part is not None:
            self._part.unlink(missing_ok=True)
            self._part = None
        self.events.append(('cancelled', 0.0))
        return True


class Sender:
    def __init__(self, path, session):
        self.path = Path(path)
        self.session = session
        self._handle = open(self.path, 'rb')
        self._remaining = session['size']
        self.done = self._remaining == 0

    def pump(self, receiver, chunk=1 << 16):
        if self.done:
            return 0
        data = self._handle.read(min(chunk, self._remaining))
        if not data:
            self.done = True
            return 0
        receiver.write(data)
        self._remaining -= len(data)
        self.done = self._remaining == 0
        return len(data)

    def close(self):
        self._handle.close()
