"""Minimal account service for syncing remote-control connection history.

The server stores only:
  - a salted PBKDF2 password hash for login;
  - an opaque client-encrypted password blob per device (never decryptable here);
  - connection history metadata.

It deliberately has no knowledge of the 6-digit device passwords.  Clients derive
an AES-GCM key from the account password (PBKDF2-HMAC-SHA256, fixed salt
"rtc-account-sync-v1|<username>") and encrypt each device password locally.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import parse_qs, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER_RE = re.compile(r'^[A-Za-z0-9_.@+-]{3,64}$')
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
CODE_RE = re.compile(r'^[0-9A-Za-z_-]{1,64}$')
PBKDF2_ITER = 210000
TOKEN_DAYS = 90
MAX_BODY = 256 * 1024
MAX_ITEMS = 2000


def now_ms():
    return int(time.time() * 1000)


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITER)


def token_hash(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.init()

    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA foreign_keys=ON')
        return con

    def init(self):
        with self.lock, self.connect() as con:
            con.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tokens (
                    token_hash TEXT PRIMARY KEY,
                    username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
                    device_code TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    last_connected INTEGER NOT NULL DEFAULT 0,
                    connect_count INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    secret_blob TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (username, device_code)
                );
            ''')
            cols = [r[1] for r in con.execute('PRAGMA table_info(users)').fetchall()]
            if 'email' not in cols:
                con.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")

    def register(self, username, password, email=''):
        if not USER_RE.match(username):
            raise ValueError('invalid username')
        if not isinstance(password, str) or len(password) < 8 or len(password) > 256:
            raise ValueError('password must be 8-256 characters')
        if email is not None and str(email) != '':
            email = str(email).strip()
            if not EMAIL_RE.match(email) or len(email) > 254:
                raise ValueError('invalid email')
        salt = secrets.token_bytes(16)
        pwhash = hash_password(password, salt)
        with self.lock, self.connect() as con:
            try:
                con.execute('INSERT INTO users(username, salt, password_hash, email, created_at) VALUES (?,?,?,?,?)',
                            (username, salt, pwhash, email or '', now_ms()))
            except sqlite3.IntegrityError:
                raise ValueError('username exists')
            token = self.issue_token(con, username)
        return token

    def reset_password(self, username, email, new_password):
        if not isinstance(username, str) or not USER_RE.match(username):
            raise ValueError('invalid credentials')
        if not isinstance(new_password, str) or len(new_password) < 8 or len(new_password) > 256:
            raise ValueError('password must be 8-256 characters')
        email = str(email or '').strip()
        if not EMAIL_RE.match(email) or len(email) > 254:
            raise ValueError('invalid credentials')
        salt = secrets.token_bytes(16)
        pwhash = hash_password(new_password, salt)
        with self.lock, self.connect() as con:
            row = con.execute('SELECT email FROM users WHERE username=?', (username,)).fetchone()
            if not row:
                hash_password(new_password, b'0' * 16)
                raise ValueError('invalid credentials')
            stored = str(row[0] or '').strip()
            if not stored or stored.lower() != email.lower():
                hash_password(new_password, b'0' * 16)
                raise ValueError('invalid credentials')
            con.execute('UPDATE users SET salt=?, password_hash=? WHERE username=?', (salt, pwhash, username))
            con.execute('DELETE FROM tokens WHERE username=?', (username,))
            con.execute("UPDATE history SET secret_blob='' WHERE username=?", (username,))
            token = self.issue_token(con, username)
        return token

    def issue_token(self, con, username):
        token = secrets.token_urlsafe(32)
        expires = now_ms() + TOKEN_DAYS * 86400 * 1000
        con.execute('INSERT INTO tokens(token_hash, username, expires_at) VALUES (?,?,?)',
                    (token_hash(token), username, expires))
        return token

    def login(self, username, password):
        if not isinstance(username, str) or not isinstance(password, str):
            raise ValueError('invalid credentials')
        with self.lock, self.connect() as con:
            row = con.execute('SELECT salt, password_hash FROM users WHERE username=?', (username,)).fetchone()
            if not row:
                # Keep response time roughly uniform for unknown usernames.
                hash_password(password, b'0' * 16)
                raise ValueError('invalid credentials')
            salt, expected = row
            observed = hash_password(password, salt)
            if not hmac.compare_digest(observed, expected):
                raise ValueError('invalid credentials')
            token = self.issue_token(con, username)
        return token

    def auth(self, token):
        if not token or len(token) > 512:
            return None
        th = token_hash(token)
        with self.lock, self.connect() as con:
            row = con.execute('SELECT username, expires_at FROM tokens WHERE token_hash=?', (th,)).fetchone()
            if not row or row[1] < now_ms():
                return None
            return row[0]

    def delete_history(self, username, code):
        with self.lock, self.connect() as con:
            cur = con.execute('DELETE FROM history WHERE username=? AND device_code=?', (username, code))
            return cur.rowcount

    def get_history(self, username):
        with self.lock, self.connect() as con:
            rows = con.execute('''SELECT device_code,name,last_connected,connect_count,note,secret_blob,updated_at
                                  FROM history WHERE username=? ORDER BY last_connected DESC, device_code''',
                               (username,)).fetchall()
        return [dict(device_code=r[0], name=r[1], last_connected=r[2], connect_count=r[3],
                     note=r[4], secret_blob=r[5], updated_at=r[6]) for r in rows]

    def put_history(self, username, items):
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            raise ValueError('invalid items')
        clean = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('invalid item')
            code = item.get('device_code')
            if not isinstance(code, str) or not CODE_RE.match(code):
                raise ValueError('invalid device_code')
            name = item.get('name', '')
            note = item.get('note', '')
            blob = item.get('secret_blob', '')
            last = item.get('last_connected', 0)
            count = item.get('connect_count', 0)
            updated = item.get('updated_at', 0)
            if not isinstance(name, str) or len(name) > 256:
                raise ValueError('invalid name')
            if not isinstance(note, str) or len(note) > 1024:
                raise ValueError('invalid note')
            if not isinstance(blob, str) or len(blob) > 2048:
                raise ValueError('invalid secret_blob')
            if not isinstance(last, int) or last < 0:
                raise ValueError('invalid last_connected')
            if not isinstance(count, int) or count < 0 or count > 10**9:
                raise ValueError('invalid connect_count')
            if not isinstance(updated, int) or updated < 0:
                raise ValueError('invalid updated_at')
            clean.append((username, code, name, last, count, note, blob, updated))
        with self.lock, self.connect() as con:
            for row in clean:
                con.execute('''INSERT INTO history(username,device_code,name,last_connected,connect_count,note,secret_blob,updated_at)
                               VALUES (?,?,?,?,?,?,?,?)
                               ON CONFLICT(username,device_code) DO UPDATE SET
                                 name=excluded.name,
                                 last_connected=excluded.last_connected,
                                 connect_count=excluded.connect_count,
                                 note=excluded.note,
                                 secret_blob=CASE WHEN excluded.secret_blob<>'' THEN excluded.secret_blob ELSE history.secret_blob END,
                                 updated_at=excluded.updated_at
                               WHERE excluded.updated_at >= history.updated_at''', row)
            rows = con.execute('''SELECT device_code,name,last_connected,connect_count,note,secret_blob,updated_at
                                  FROM history WHERE username=? ORDER BY last_connected DESC, device_code''',
                               (username,)).fetchall()
        return [dict(device_code=r[0], name=r[1], last_connected=r[2], connect_count=r[3],
                     note=r[4], secret_blob=r[5], updated_at=r[6]) for r in rows]


class Handler(BaseHTTPRequestHandler):
    store = None
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        # Keep access logs free of paths/queries that might identify users.
        return

    def send_json(self, status, obj):
        raw = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def read_json(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('bad length')
        if length < 0 or length > MAX_BODY:
            raise ValueError('body too large')
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode('utf-8'))
        except Exception:
            raise ValueError('bad json')
        if not isinstance(obj, dict):
            raise ValueError('bad json')
        return obj

    def auth_user(self):
        auth = self.headers.get('Authorization', '')
        if not auth.startswith('Bearer '):
            return None
        return self.store.auth(auth[7:].strip())

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path == '/rtc-account/health':
            self.send_json(200, {'ok': True})
            return
        if path == '/rtc-account/history':
            user = self.auth_user()
            if not user:
                self.send_json(401, {'error': 'unauthorized'})
                return
            self.send_json(200, {'items': self.store.get_history(user)})
            return
        self.send_json(404, {'error': 'not found'})

    def do_DELETE(self):
        parsed = urlsplit(self.path)
        if parsed.path != '/rtc-account/history':
            self.send_json(404, {'error': 'not found'})
            return
        user = self.auth_user()
        if not user:
            self.send_json(401, {'error': 'unauthorized'})
            return
        codes = parse_qs(parsed.query).get('device_code') or []
        if len(codes) != 1 or not CODE_RE.match(codes[0]):
            self.send_json(400, {'error': 'invalid device_code'})
            return
        deleted = self.store.delete_history(user, codes[0])
        self.send_json(200, {'ok': True, 'deleted': deleted})

    def do_POST(self):
        path = self.path.split('?', 1)[0]
        try:
            if path == '/rtc-account/register':
                body = self.read_json()
                token = self.store.register(str(body.get('username', '')), body.get('password'), str(body.get('email', '') or ''))
                self.send_json(200, {'token': token, 'username': body.get('username')})
                return
            if path == '/rtc-account/login':
                body = self.read_json()
                token = self.store.login(str(body.get('username', '')), body.get('password'))
                self.send_json(200, {'token': token, 'username': body.get('username')})
                return
            if path == '/rtc-account/reset':
                body = self.read_json()
                token = self.store.reset_password(str(body.get('username', '')), body.get('email'), body.get('new_password'))
                self.send_json(200, {'token': token, 'username': body.get('username')})
                return
        except ValueError as exc:
            msg = str(exc)
            status = 409 if msg == 'username exists' else (401 if msg == 'invalid credentials' else 400)
            self.send_json(status, {'error': msg})
            return
        self.send_json(404, {'error': 'not found'})

    def do_PUT(self):
        path = self.path.split('?', 1)[0]
        if path != '/rtc-account/history':
            self.send_json(404, {'error': 'not found'})
            return
        user = self.auth_user()
        if not user:
            self.send_json(401, {'error': 'unauthorized'})
            return
        try:
            body = self.read_json()
            items = self.store.put_history(user, body.get('items'))
        except ValueError as exc:
            self.send_json(400, {'error': str(exc)})
            return
        self.send_json(200, {'items': items})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=9084)
    ap.add_argument('--db', required=True)
    args = ap.parse_args()
    Handler.store = Store(args.db)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print('rtc-account listening on %s:%d' % (args.host, args.port), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
