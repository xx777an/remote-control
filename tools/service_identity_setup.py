"""Create a SYSTEM-owned device identity and machine-scope DPAPI credential.

Run as SYSTEM (for example through RtcSystemService's queue) with the bundled runtime.
Produces:
  <profile>/RemoteClientLanTrial-identity-v2/ (identity.pem/key, locator9.txt, listen9-<ip>.json)
  <out> (service.json) with DPAPI-LocalMachine protected 6-digit password.
Never prints the password.
"""
import argparse
import base64
import json
import os
import re
import secrets
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--app-root', default=r'C:\rtc-numeric\RemoteClientLanTrial')
    ap.add_argument('--profile', required=True)
    ap.add_argument('--address', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--password', default='')
    ap.add_argument('--password-disabled', action='store_true')
    ap.add_argument('--allow-approval', action='store_true')
    ap.add_argument('--shared-spec', default='', help='JSON with existing identity path, device_code and machine DPAPI password')
    ap.add_argument('--allow-shared-auto', action='store_true')
    args = ap.parse_args()
    sys.path.insert(0, args.app_root)
    from lan_auto_identity import (configure, operator, FOLDER, CERT, KEY, NUMERIC_CODE,
                                   attrs, write_private, require_private)
    import win32crypt, win32file
    shared = None
    pwd_len = 0
    if args.shared_spec:
        shared = json.loads(Path(args.shared_spec).read_text('utf-8'))
        src_cfg = Path(shared['identity'])
        if not src_cfg.is_file():
            raise SystemExit('shared identity missing')
        idcfg = json.loads(src_cfg.read_text('utf-8'))
        code = str(idcfg.get('device_code') or shared.get('device_code') or '')
        if not re.fullmatch(r'[0-9]{9}', code, re.UNICODE) or idcfg.get('numeric') is not True:
            raise SystemExit('shared identity is not numeric nine-digit')
        pwd_enc = base64.b64decode(shared['password_dpapi'])
        password_enabled = bool(shared.get('password_enabled', True))
        if password_enabled:
            try:
                _d, plain = win32crypt.CryptUnprotectData(pwd_enc, None, None, None, 4)
                plain_text = plain if isinstance(plain, str) else plain.decode('ascii')
                if not re.fullmatch(r'[0-9]{6}', plain_text):
                    raise SystemExit('shared password is not six digits')
                pwd_len = len(plain_text)
            except SystemExit:
                raise
            except Exception:
                raise SystemExit('shared password cannot be decoded')
        # Copy the user's identity material into the SYSTEM-only service profile so
        # load_config's strict private-directory check passes while the device code,
        # certificate and key stay identical to the interactive panel.
        sid = operator(allow_system=True)
        src_dir = src_cfg.parent
        root = Path(args.profile) / FOLDER
        if not root.exists():
            win32file.CreateDirectory(str(root), attrs(sid, directory=True))
        require_private(root, sid, directory=True)
        def put(name, data):
            dst = root / name
            if dst.exists():
                require_private(dst, sid, directory=False)
                with open(dst, 'wb') as f:
                    f.write(data)
            else:
                write_private(dst, data, sid)
        for name in (CERT, KEY, NUMERIC_CODE):
            src = src_dir / name
            if not src.is_file():
                raise SystemExit('shared identity file missing: ' + name)
            put(name, src.read_bytes())
        listen_name = 'listen9-' + args.address + '.json'
        cfg_path = root / listen_name
        put(listen_name, src_cfg.read_bytes())
    else:
        code, cfg_path = configure(Path(args.profile), args.address, numeric=True, allow_system=True)
        pwd = '-' if args.password_disabled else (args.password or ('%06d' % (secrets.randbelow(1000000))))
        pwd_enc = win32crypt.CryptProtectData(pwd.encode('ascii'), 'yuankong-service', None, None, None, 4)
        password_enabled = not args.password_disabled
        pwd_len = len(pwd) if pwd != '-' else 0
        shared = None
    settings = {
        'app_root': args.app_root,
        'identity': str(cfg_path),
        'device_code': code,
        'password_dpapi': base64.b64encode(pwd_enc).decode('ascii'),
        'password_enabled': password_enabled,
        'allow_approval': bool(args.allow_approval),
        'operator_sid': operator(allow_system=True),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.tmp')
    tmp.write_text(json.dumps(settings, indent=1), encoding='utf-8')
    os.replace(tmp, out)
    result = {'ok': True, 'code': code, 'identity': str(cfg_path), 'config': str(out),
              'password_enabled': password_enabled, 'password_length': pwd_len}
    res = Path(args.out).with_suffix('.result.json')
    res.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    print('identity ready code=%s config=%s' % (code, out))


if __name__ == '__main__':
    main()
