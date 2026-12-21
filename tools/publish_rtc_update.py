"""Publish a remote-control trial update: zip the changed files and write version.json.

The app's 检查更新 button fetches
    http://192.168.6.2:9080/rtc-updates/version.json
    {"version": "...", "file": "...zip", "sha256": "...", "notes": "..."}
and applies the zip over its install root (C:\\rtc-numeric\\RemoteClientLanTrial) after
exit. Paths inside the zip are relative to that root.

Usage:
    python publish_rtc_update.py --version 2026.12.15.1 --notes "修了什么"
        [--file RemoteClientLanTrial.exe ...]   # default: the files we normally ship
The files are copied from the local install root, so deploy to xj-f first.
"""
import argparse
import base64
import hashlib
import json
import os
import shutil
import time
import zipfile
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from pathlib import Path

ROOT_DIR = Path(r'C:\rtc-numeric\RemoteClientLanTrial')
PUBLISH_DIR = Path(r'C:\hermes\share\rtc-updates')
BUILD_EXE = Path(__file__).resolve().parents[1] / 'spikes/windows-client-lan/out/RemoteClientLanTrial.exe'
DEFAULT_FILES = [
    'RemoteClientLanTrial.exe',
    'rtc_remote_update.py',
    'RtcSystemService.exe',
    'relay-nodes.txt',
    'lan_backend.py',
    'lan_engine.py',
    'lan_numeric_backend.py',
    'rtc-lan-auth9.exe',
    'lan_discovery.py',
    'rtc_directory.py',
    'rtc_relay.py',
    'rtc_turn.py',
    'rtc_account.py',
    'rtc_account_client.py',
    'rtc_android_gateway.py',
    'nat_map.py',
    'udp_tunnel.py',
    'viewer/ffdec_client.exe',
    'viewer/RtcFileManager.exe',
    'viewer/vplenc-combined.exe',
    'engine/tools/native_stream.py',
    'engine/tools/input_server.py',
    'engine/tools/input_supervisor.py',
    'engine/tools/rtc_gamepad.py',
    'engine/tools/ViGEmClient.dll',
    'engine/tools/warm_input.py',
    'engine/tools/warm_route.py',
    'engine/tools/capture_pool.py',
    'engine/tools/vdd_ctl.py',
    'engine/tools/display_scale.py',
    'engine/tools/display_topology.py',
]


def publish_android(args):
    """Publish a signed Android feed without changing the Windows release."""
    import re
    import subprocess
    import tempfile
    project = Path(__file__).resolve().parents[1]
    tool = project / 'spikes/003-android/.tools'
    kit = tool / 'build-zip/android-15'
    java = next((tool / 'jdk-zip').glob('jdk-*')) / 'bin/java.exe'
    apk = project / 'android/Yuankong/out/yuankong-mobile-debug.apk'
    def output(*cmd):
        return subprocess.check_output(list(map(str, cmd)), timeout=40).decode('utf8', 'replace')
    if args.file or not re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}', args.version) or len(args.notes.encode('utf-16le'))>1600:
        raise SystemExit('Invalid version, notes or APK override')
    content = apk.read_bytes()
    if not 0 < len(content) <= 32*1024*1024:
        raise SystemExit('Bad APK size')
    with tempfile.TemporaryDirectory() as tmp:
        checked = Path(tmp) / 'release.apk'
        checked.write_bytes(content)
        line = output(kit/'aapt2.exe', 'dump', 'badging', checked).splitlines()[0]
        info = re.match(r"package: name='cn.xjann.remote' versionCode='([0-9]+)' versionName='([^']+)'", line)
        if not info or info[2] != args.version or not 0 < int(info[1]) <= 2100000000:
            raise SystemExit('Wrong application or version')
        signers = output(java, '-jar', kit/'lib/apksigner.jar', 'verify', '--print-certs', checked)
        if re.findall(r'certificate SHA-256 digest: ([a-f0-9]+)', signers) != ['46d7219bba574468f9668a9d4090f16e2b72972b56ead68e9aaed12fb44e585b']:
            raise SystemExit('Wrong APK signer')
    code = int(info[1])
    name = 'yuankong-mobile-%s.apk' % args.version
    digest = hashlib.sha256(content).hexdigest()
    metadata = dict(package='cn.xjann.remote', code=code, version=args.version, file=name,
                    size=len(content), sha256=digest, notes=args.notes)
    data = json.dumps(metadata, ensure_ascii=False, separators=(',', ':')).encode('utf8')
    key_path = Path(os.environ.get('RTC_UPDATE_SIGN_KEY', r'C:\rtc-numeric\RemoteClientLanTrial\update-sign-key.pem'))
    priv = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    pub = priv.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    if hashlib.sha256(pub).hexdigest() != '999de4246e5b2405e7924137748e93ae83ce574f02e0de3a4d76ff10b1c8fbc0':
        raise SystemExit('Wrong update signing key')
    sig = priv.sign(data, padding.PKCS1v15(), hashes.SHA256())
    envelope = json.dumps(dict(payload=base64.b64encode(data).decode(), signature=base64.b64encode(sig).decode())).encode()
    folder = PUBLISH_DIR / 'android'
    manifest = folder / 'version.json'
    if manifest.exists():
        previous = json.loads(manifest.read_bytes())
        payload = base64.b64decode(previous['payload'])
        priv.public_key().verify(base64.b64decode(previous['signature']), payload, padding.PKCS1v15(), hashes.SHA256())
        if code <= json.loads(payload)['code']:
            raise SystemExit('Increase versionCode before publishing')
    if (folder/name).exists() and (folder/name).read_bytes() != content:
        raise SystemExit('Version filename already exists with different content')
    if not args.check:
        folder.mkdir(parents=True,exist_ok=True)
        for dest, blob in [(folder/name,content),(manifest,envelope)]:
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
                f.write(blob)
            try:
                os.replace(f.name,dest)
            finally:
                Path(f.name).unlink(missing_ok=True)
    print('Android', 'checked' if args.check else 'published', args.version, code, digest[:12])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', required=True)
    ap.add_argument('--notes', default='')
    ap.add_argument('--file', action='append', default=None)
    ap.add_argument('--root', default=str(ROOT_DIR))
    ap.add_argument('--android', action='store_true', help='Publish the signed Android APK from the build output')
    ap.add_argument('--check', action='store_true', help='Validate Android package without publishing')
    args = ap.parse_args()
    if args.android:
        return publish_android(args)
    if args.check:
        ap.error('--check is only supported with --android')
    root = Path(args.root)
    files = args.file or DEFAULT_FILES
    PUBLISH_DIR.mkdir(parents=True, exist_ok=True)
    name = 'RemoteClientLanTrial-%s.zip' % args.version
    out = PUBLISH_DIR / name
    tmp = out.with_suffix('.zip.tmp')
    missing = []
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in files:
            src = root / rel
            if rel == 'RemoteClientLanTrial.exe' and BUILD_EXE.is_file():
                # The freshly built UI exe is authoritative; the install-root copy can
                # still be the previous release when publish runs before deploy.
                probe = BUILD_EXE.read_bytes().decode('utf-16le', 'ignore')
                if args.version in probe:
                    src = BUILD_EXE
            if not src.is_file():
                missing.append(rel)
                continue
            z.write(src, rel.replace('\\', '/'))
        if 'RemoteClientLanTrial.exe' in files:
            packed = z.read('RemoteClientLanTrial.exe').decode('utf-16le', 'ignore')
            if args.version not in packed:
                tmp.unlink()
                raise SystemExit('packaged RemoteClientLanTrial.exe does not embed version %s' % args.version)
    if missing:
        tmp.unlink()
        raise SystemExit('missing files: %s' % ', '.join(missing))
    os.replace(tmp, out)
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest = {
        'version': args.version,
        'file': name,
        'sha256': sha,
        'notes': args.notes,
        'built': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    key_path = Path(os.environ.get('RTC_UPDATE_SIGN_KEY', r'C:\rtc-numeric\RemoteClientLanTrial\update-sign-key.pem'))
    if not key_path.is_file():
        tmp2 = PUBLISH_DIR / name
        if tmp2.exists(): tmp2.unlink()
        raise SystemExit('missing update signing key: %s' % key_path)
    priv = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    signed_blob = ('%s|%s|%s' % (args.version, name, sha)).encode('utf-8')
    manifest['signature'] = base64.b64encode(priv.sign(signed_blob, padding.PKCS1v15(), hashes.SHA256())).decode('ascii')
    (PUBLISH_DIR / 'version.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                              encoding='utf-8')
    # keep only the last five packages
    old = sorted(PUBLISH_DIR.glob('RemoteClientLanTrial-*.zip'), key=lambda p: p.stat().st_mtime)
    for p in old[:-5]:
        p.unlink()
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
