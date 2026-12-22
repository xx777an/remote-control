"""Fetch and apply a custom yuankong server profile on Windows.

Usage (run elevated):
    runtime\\python.exe rtc_apply_server.py --url https://rtc.example.com:9444 --token TOKEN
    runtime\\python.exe rtc_apply_server.py --clear

Writes:
    C:\\ProgramData\\yuankong\\server.json            (URL + token + cached config)
    C:\\ProgramData\\yuankong\\android-gateway\\       (per-server gateway TLS pair)
and adds/removes the managed "android" gateway process in managed.json.
The caller is responsible for restarting yuankong-service/app afterwards.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import rtc_server_config as cfgmod  # noqa: E402

DATA_ROOT = Path(os.environ.get('RTC_DATA_DIR', r'C:\ProgramData\yuankong'))


def write_json_atomic(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(obj, ensure_ascii=False, indent=1).encode('utf-8')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix='.rtc-', suffix='.json', delete=False) as f:
            tmp = f.name
            f.write(blob)
        os.replace(tmp, str(path))
        tmp = None
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def secure_file(path: Path):
    if os.name != 'nt':
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return
    try:
        subprocess.run(['icacls.exe', str(path), '/inheritance:r',
                        '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F', '*S-1-5-19:F'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def gateway_entry(app_root: Path, data_root: Path, gw_dir: Path):
    svc = data_root / 'service'
    return {
        'name': 'android',
        'desktop': 'default',
        'exe': str(app_root / 'runtime' / 'python.exe'),
        'args': [
            '-u', '-B', str(app_root / 'rtc_android_gateway.py'),
            '--host', '0.0.0.0', '--port', '9460',
            '--cert', str(gw_dir / 'cert.pem'), '--key', str(gw_dir / 'key.pem'),
            '--service-json', str(svc / 'service.json'),
            '--app-root', str(app_root),
            '--log', str(svc / 'android-gateway.log'),
        ],
        'restart_ms': 3000,
        'cwd': str(app_root),
        'log': str(svc / 'android-gateway-stdout.log'),
    }


def update_managed(app_root: Path, data_root: Path, include_gateway: bool):
    managed = data_root / 'service' / 'managed.json'
    try:
        doc = json.loads(managed.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict):
        return False
    procs = [p for p in (doc.get('processes') or []) if isinstance(p, dict)]
    others = [p for p in procs if p.get('name') != 'android']
    if include_gateway:
        gw_dir = data_root / 'android-gateway'
        others.append(gateway_entry(app_root, data_root, gw_dir))
    doc['processes'] = others
    if not doc.get('stop_flag'):
        doc['stop_flag'] = str(data_root / 'service' / 'stop.flag')
    write_json_atomic(managed, doc)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='')
    ap.add_argument('--token', default='')
    ap.add_argument('--fp', default='')
    ap.add_argument('--invite', default='')
    ap.add_argument('--clear', action='store_true')
    ap.add_argument('--app-root', default=str(HERE))
    ap.add_argument('--data-root', default=str(DATA_ROOT))
    args = ap.parse_args()
    if not args.token:
        args.token = os.environ.get('RTC_SERVER_TOKEN', '')
    if not args.fp:
        args.fp = os.environ.get('RTC_SERVER_FP', '')
    data_root = Path(args.data_root)
    app_root = Path(args.app_root)
    if args.clear:
        cfgmod.clear_profile(str(data_root))
        gw = data_root / 'android-gateway'
        for name in ('cert.pem', 'key.pem'):
            try:
                (gw / name).unlink()
            except FileNotFoundError:
                pass
        update_managed(app_root, data_root, False)
        print(json.dumps({'ok': True, 'cleared': True}, ensure_ascii=False))
        return 0
    raw = (args.invite or args.url or '').strip()
    if not raw:
        print(json.dumps({'ok': False, 'error': '请填写服务器地址或邀请码'}, ensure_ascii=False))
        return 2
    token = args.token
    fp = args.fp
    try:
        invite = cfgmod.parse_invite(raw)
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return 2
    if invite:
        raw = invite['url']
        token = invite['token'] or token
        fp = fp or invite['fingerprint']
    try:
        cfg = cfgmod.fetch_config(raw, token, fingerprint=fp)
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return 1
    cfgmod.save_profile(raw, token, cfg, str(data_root), fingerprint=fp)
    secure_file(cfgmod.config_path(str(data_root)))
    gw = data_root / 'android-gateway'
    cert = cfg.get('gateway_cert')
    key = cfg.get('gateway_key')
    have_gw = bool(cert and key)
    if have_gw:
        gw.mkdir(parents=True, exist_ok=True)
        for name, text in (('cert.pem', cert), ('key.pem', key)):
            path = gw / name
            path.write_text(text, encoding='ascii')
            secure_file(path)
        try:
            subprocess.run(['icacls.exe', str(gw), '/inheritance:r',
                            '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F'],
                           capture_output=True, timeout=10)
        except Exception:
            pass
    else:
        for name in ('cert.pem', 'key.pem'):
            try:
                (gw / name).unlink()
            except FileNotFoundError:
                pass
    update_managed(app_root, data_root, have_gw)
    print(json.dumps({'ok': True, 'base_url': cfg.get('base_url'), 'name': cfg.get('name') or '',
                      'gateway': have_gw, 'relay': cfg.get('relay') or [], 'tls_fp': fp or ''}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
