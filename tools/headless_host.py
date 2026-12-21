"""Headless numeric host supervisor for the SYSTEM service.

Reads a machine-scoped service.json (created by service_identity_setup.py), starts
lan_backend.py as a child, registers the DPAPI-protected password with the broker,
auto-answers HOST_PREPARE and rejects interactive approval requests (no UI on the
lock/logon desktop). Runs under SYSTEM via RtcSystemService.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
import win32crypt


def decode_password(cfg):
    if not cfg.get('password_enabled', True):
        return '-'
    raw = base64.b64decode(cfg['password_dpapi'])
    _desc, data = win32crypt.CryptUnprotectData(raw, None, None, None, 4)
    return data if isinstance(data, str) else data.decode('ascii')


class Host:
    def __init__(self, config_path):
        self.config_path = Path(config_path)
        self.cfg = json.loads(self.config_path.read_text('utf-8'))
        self.dir = self.config_path.parent
        self.log_path = self.dir / 'headless.log'
        self.log_lock = threading.Lock()
        self.proc = None
        self.stop_flag = self.dir / 'stop.flag'
        self.password = decode_password(self.cfg)
        self.password_rev = 0
        self.password_ok = False
        self.last_password_try = 0.0

    def log(self, msg):
        line = '%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg)
        with self.log_lock:
            try:
                with open(self.log_path, 'a', encoding='utf-8') as f:
                    f.write(line)
            except OSError:
                pass

    def send(self, line):
        p = self.proc
        if not p or p.poll() is not None or not p.stdin:
            return False
        try:
            p.stdin.write(line + '\n')
            p.stdin.flush()
            if line.split(' ', 1)[0] == 'PASSWORD':
                self.log('ui->backend PASSWORD rev=%s enabled=%s len=%d' % (
                    line.split(' ')[1], '0' if line.endswith(' -') else '1',
                    0 if line.endswith(' -') else len(line.split(' ')[2])))
            else:
                self.log('ui->backend ' + line)
            return True
        except OSError as exc:
            self.log('send failed: %r' % (exc,))
            return False

    def apply_password(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_password_try < 3.0:
            return
        self.last_password_try = now
        self.password_rev += 1
        self.send('PASSWORD %d %s' % (self.password_rev, self.password))

    def handle_event(self, line):
        parts = line.strip().split(' ')
        if not parts or not parts[0]:
            return
        op = parts[0]
        self.log('backend->ui ' + line.strip())
        if op == 'READY':
            self.password_ok = False
            self.apply_password(force=True)
        elif op == 'PASSWORD_APPLIED':
            self.password_ok = len(parts) >= 3 and parts[2] == '1'
            if not self.password_ok:
                threading.Timer(3.0, self.apply_password, args=(True,)).start()
        elif op == 'PASSWORD_FAILED':
            self.password_ok = False
            threading.Timer(5.0, self.apply_password, args=(True,)).start()
        elif op == 'HOST_PREPARE' and len(parts) >= 2:
            self.send('HOST_READY ' + parts[1])
        elif op == 'REQUEST' and len(parts) >= 4:
            if self.cfg.get('allow_approval'):
                # No local UI exists on the logon/lock desktop; do not auto-approve.
                self.log('approval request rejected (headless has no confirmation UI)')
            self.send('REJECT %s %s' % (parts[1], parts[3]))
        elif op in ('HOST', 'CLOSED', 'ERROR'):
            pass

    def run_backend(self):
        backend = Path(self.cfg['app_root']) / 'lan_backend.py'
        env = dict(os.environ)
        env['RTC_HEADLESS_GDI'] = '1'
        name = self.cfg.get('device_name')
        if name:
            env['RTC_LAN_DEVICE_NAME'] = str(name)
        cmd = [sys.executable, '-u', str(backend), str(self.cfg['identity'])]
        self.log('starting backend: ' + ' '.join(cmd))
        with open(self.dir / 'backend.stderr.log', 'ab') as errf:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf,
                                         text=True, encoding='ascii', errors='replace', bufsize=1,
                                         cwd=str(Path(self.cfg['app_root'])), env=env)

            def reader():
                assert self.proc.stdout is not None
                for raw in self.proc.stdout:
                    self.handle_event(raw)
            t = threading.Thread(target=reader, daemon=True)
            t.start()
            while self.proc.poll() is None:
                if self.stop_flag.exists():
                    self.log('stop flag found, stopping backend')
                    try:
                        self.send('QUIT')
                    except Exception:
                        pass
                    time.sleep(0.5)
                    if self.proc.poll() is None:
                        self.proc.terminate()
                    break
                time.sleep(0.25)
            code = self.proc.wait()
            self.log('backend exited code=%s' % code)
        self.proc = None

    def run(self):
        self.log('headless host starting code=%s identity=%s' % (
            self.cfg.get('device_code'), self.cfg.get('identity')))
        while not self.stop_flag.exists():
            try:
                self.run_backend()
            except Exception as exc:
                self.log('supervisor error: %r' % (exc,))
            if self.stop_flag.exists():
                break
            self.log('restarting backend in 3s')
            time.sleep(3.0)
        self.log('headless host stopped')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('config')
    args = ap.parse_args()
    Host(args.config).run()


if __name__ == '__main__':
    main()
