"""Build a credential-free portable S9.1 engineering bundle."""
from pathlib import Path
import argparse
import base64
import hashlib
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import json
import asyncio

from test_lan_backend import Lan
from lan_engine import FILES

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / 'out'
UI_SOURCES = ['TrialForm.cs', 'TrialProcess.cs', 'TrialStore.cs', 'TrialHistory.cs', 'TrialFirewall.cs']
NUMERIC_DEFINE = '/define:TRIAL_NUMERIC_DEFAULT'
NUMERIC_FILES = ('lan_numeric_backend.py', 'lan_numeric_bridge.py', 'lan_numeric_ipc.py', 'lan_numeric_state.py')
CLIPBOARD_FILES = ('clipboard_text.py', 'clipboard_filewire.py',
                   'clipboard_file_session.py', 'clipboard_virtual.dll')
AUDIO_FILES = {
    'rtc_audio.py': ROOT / 'tools/rtc_audio.py',
    'rtc_audio_capture.exe': ROOT / 'spikes/008-audio/rtc_audio_capture.exe',
    'ffmpeg.exe': Path('C:/Program Files/ImageMagick-7.1.2-Q16-HDRI/ffmpeg.exe'),
    'ffplay.exe': ROOT / 'tmp/ffplay-s81.exe',
}
VIEWER_DLL = re.compile(r'(?:avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale)-[0-9]+[.]dll')
IDENTITY_VERSIONS = {'cryptography': '50.0.2', 'pywin32': '311', 'cffi': '2.1.1', 'pycparser': '3.11'}
WIN32_IDENTITY_FILES = {
    'win32/_win32sysloader.pyd', 'win32/win32api.pyd', 'win32/win32file.pyd', 'win32/win32security.pyd',
    'win32/win32crypt.pyd',
    'win32/lib/pywintypes.py', 'win32/lib/win32con.py', 'pywin32_system32/pywintypes314.dll',
}


def stage_viewer(source, destination):
    destination.mkdir()
    shutil.copy2(source / 'ffdec_client.exe', destination / 'ffdec_client.exe')
    for asset in sorted(source.iterdir()):
        if asset.is_file() and VIEWER_DLL.fullmatch(asset.name):
            shutil.copy2(asset, destination / asset.name)


def publish_candidate(build, archive):
    # Same volume, atomic and exclusive even if another build wins the race.
    os.link(build, archive)


def stage_identity_runtime(runtime):
    for name, version in IDENTITY_VERSIONS.items():
        dist = importlib.metadata.distribution(name)
        if dist.version != version:
            raise ValueError(f'{name} must be installed at tested version {version}')
        count = 0
        for file in dist.files or ():
            rel = file.as_posix()
            if name == 'pywin32' and rel in WIN32_IDENTITY_FILES:
                dest = runtime / file.name
            elif name == 'pywin32' and rel == 'win32/license.txt':
                dest = runtime / 'identity-licenses' / 'pywin32-license.txt'
            elif name != 'pywin32' and (rel.startswith(name + '/') and file.suffix in ('.py', '.pyd', '.dll', '.typed') or
                                          name == 'cffi' and re.fullmatch(r'_cffi_backend[.]cp314-win_amd64[.]pyd', rel)):
                dest = runtime / rel
            elif rel.startswith(f'{name}-{version}.dist-info/licenses/') and '..' not in file.parts:
                dest = runtime / 'identity-licenses' / name / file.name
            else:
                continue
            body = file.locate().read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b'=').decode('ascii')
            if file.hash is None or file.hash.mode != 'sha256' or file.hash.value != digest or file.size != len(body):
                raise ValueError('unverified embedded runtime file: ' + rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as f:
                f.write(body)
            count += 1
        if count == 0:
            raise ValueError('no identity runtime files found for ' + name)


def check_extracted_identity(stage, *, numeric=False):
    from build import compile_exe
    # The credential tree belongs under a user profile, not deep inside the
    # extracted ZIP. .NET Framework's path limit includes both full pins.
    with tempfile.TemporaryDirectory(prefix='rtc9-' if numeric else 'first-run ') as profiles:
        arg = [str(stage / 'runtime/python.exe'), '-I', '-B', str(stage / 'lan_auto_identity.py'), '127.0.0.1']
        codes = set()
        for n in range(3):
            p = Path(profiles) / f'Windows 用户 {n}'
            p.mkdir()
            command = arg + [str(p)] + (['--numeric'] if numeric else [])
            reply = subprocess.check_output(command, cwd=stage, timeout=12)
            assert reply == subprocess.check_output(command, cwd=stage, timeout=12)
            code, path = reply.decode('utf-8').splitlines()
            assert re.fullmatch(r'[0-9]{9}' if numeric else r'[A-Z2-7]{25}[AEIMQUY4]', code)
            saved = json.loads(Path(path).read_bytes())
            assert saved['device_code'] == code and saved['auto'] is True and not saved['peers']
            assert saved.get('numeric', False) is numeric
            assert Path(path).parent.parent == p
            codes.add(code)
        assert len(codes) == 3
        checkdir = Path(profiles) / 'WinForms 用户'
        checkdir.mkdir()
        ui = Path(profiles) / 'TrialAutoCheck.exe'
        compile_exe(ui, 'TrialAutoCheck', UI_SOURCES + ['TrialAutoCheck.cs'] + ([NUMERIC_DEFINE] if numeric else []))
        subprocess.run([str(ui), str(stage), str(checkdir)] + (['--numeric'] if numeric else []), cwd=stage, check=True, timeout=35)
    print('EXTRACTED_IDENTITY_BOOTSTRAP_OK distinct_profiles=3 stable_restarts=3')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-audio', action='store_true')
    parser.add_argument('--with-drop', action='store_true')
    parser.add_argument('--with-auto-identity', action='store_true')
    parser.add_argument('--numeric-broker', type=Path, help='verified Windows rtc-lan-auth9.exe to make nine-digit mode the double-click default')
    parser.add_argument('--engine-check', action='store_true')
    parser.add_argument('--output-name', help='new archive filename under out; never overwrite')
    args = parser.parse_args()
    numeric = args.numeric_broker is not None
    auto_identity = args.with_auto_identity or numeric
    if numeric and (args.numeric_broker.name != 'rtc-lan-auth9.exe' or not args.numeric_broker.is_absolute() or
                    not args.numeric_broker.is_file() or args.engine_check):
        parser.error('numeric mode requires an absolute rtc-lan-auth9.exe path; --engine-check is legacy-only')
    with_audio, with_drop = args.with_audio, args.with_drop
    encoder = os.environ.get('RTC_TRIAL_COMBINED_ENCODER')
    tag = 'two-way' if encoder else 'internal'
    name = args.output_name or ('RemoteClientLanTrial-' + tag + ('-audio' if with_audio else '') + ('-drop' if with_drop else '') + '.zip')
    if not re.fullmatch(r'RemoteClientLanTrial-[A-Za-z0-9][A-Za-z0-9.-]{0,100}[.]zip', name):
        parser.error('expected a RemoteClientLanTrial-*.zip filename, not a path')
    OUT.mkdir(exist_ok=True)
    archive = OUT / name
    if archive.exists():
        raise FileExistsError(f'{archive} already exists; choose a new --output-name')
    subprocess.run([sys.executable, '-B', 'build.py', '--check'], cwd=HERE, check=True)
    with tempfile.TemporaryDirectory(prefix='bundle check ', dir=OUT) as work:
        stage = Path(work) / 'RemoteClientLanTrial'
        runtime = stage / 'runtime'
        runtime.mkdir(parents=True)
        with zipfile.ZipFile(ROOT / 'tmp/python-3.14.7-embed-amd64.zip') as z:
            assert z.testzip() is None
            assert all(Path(n).name == n for n in z.namelist())
            z.extractall(runtime)
        for f in (HERE / 'lan_backend.py', HERE / 'lan_engine.py', HERE / 'BACKEND.md', HERE / 'UI.md'):
            shutil.copy2(f, stage / f.name)
        if numeric:
            from build import compile_exe
            compile_exe(stage / 'RemoteClientLanTrial.exe', 'TrialProgram', UI_SOURCES + [NUMERIC_DEFINE], 'winexe')
            for module in NUMERIC_FILES:
                shutil.copy2(HERE / module, stage / module)
            shutil.copy2(args.numeric_broker, stage / 'rtc-lan-auth9.exe')
        else:
            shutil.copy2(OUT / 'RemoteClientLanTrial.exe', stage / 'RemoteClientLanTrial.exe')
        if auto_identity:
            for module in ('lan_auto_identity.py', 'lan_auto_auth.py', 'lan_discovery.py'):
                shutil.copy2(HERE / module, stage / module)
            stage_identity_runtime(runtime)
        (stage / 'engine/tools').mkdir(parents=True)
        for name in FILES:
            shutil.copy2(ROOT / 'tools' / name, stage / 'engine/tools' / name)
        (stage / 'features').mkdir()
        for name in CLIPBOARD_FILES:
            shutil.copy2(ROOT / 'tools' / name, stage / 'features' / name)
        if with_audio:
            for name, source in AUDIO_FILES.items():
                shutil.copy2(source, stage / 'features' / name)
            compile_volume(stage / 'features/rtc_audio_volume.exe')
        if with_drop:
            # rtc_drop_reverse contains the Win32 staging helpers reused by
            # forward drop. Neither the UI nor LAN backend enables reverse modes.
            for name in ('rtc_drop.py', 'rtc_drop_session.py', 'rtc_drop_reverse.py'):
                shutil.copy2(ROOT / 'tools' / name, stage / 'features' / name)
            compile_resolver(stage / 'features' / 'resolve.exe')
        stage_viewer(Path(os.environ.get('RTC_TRIAL_VIEWER_DIR', str(OUT / 'viewer'))), stage / 'viewer')
        if encoder:
            # The combined encoder consumes the same FFmpeg DLLs as the viewer.
            source = Path(encoder).resolve(strict=True)
            for dll in source.parent.glob('*.dll'):
                if (stage / 'viewer' / dll.name).read_bytes() != dll.read_bytes():
                    raise ValueError('encoder/viewer FFmpeg builds differ: ' + dll.name)
            shutil.copy2(source, stage / 'viewer/vplenc-combined.exe')
        else:
            shutil.copy2(OUT / 'vplenc-trial.exe', stage / 'engine/vplenc-trial.exe')
        subprocess.run([str(runtime / 'python.exe'), '-B', '-c', 'import asyncio, ssl; print(ssl.OPENSSL_VERSION)'], cwd=stage, check=True)
        capture = 'Intel oneVPL / NVIDIA NVENC' if encoder else 'Intel oneVPL'
        startup = ('完整解压后双击 RemoteClientLanTrial.exe。程序在后台为当前 Windows 用户生成并保存设备身份，'
                   '不需手工配发。参与测试的机器须在同一局域网，并使用此新版。'
                   + ('设备码为九位数字；可用六位密码连接，也可发起申请，由双方核对后在被控端批准。' if numeric else
                      '使用“复制设备码”获得完整设备码，再用六位密码连接或发起申请。') if auto_identity else
                   '双击 RemoteClientLanTrial.exe。须由部署方先配置 device/code.txt 和 device/config.json、配发各设备独立身份。')
        (stage / 'README.txt').write_text('S9.1 内部工程包，不是正式安装包。' + chr(10) + startup +
                                         '内置采集：' + capture + '。无预装密钥、密码或明文回退。' + chr(10), encoding='utf-8-sig')
        pending = Path(work) / 'candidate.zip'
        with zipfile.ZipFile(pending, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for f in sorted(stage.rglob('*')):
                if f.is_file():
                    z.write(f, f.relative_to(stage.parent))
        with zipfile.ZipFile(pending) as z:
            assert z.testzip() is None and not any(n.endswith('.key') for n in z.namelist())
            fresh = Path(work) / 'extracted copy'
            z.extractall(fresh)
            members = len(z.namelist())
        check_extracted(fresh / stage.name)
        if auto_identity:
            check_extracted_identity(fresh / stage.name, numeric=numeric)
        if numeric:
            from probe_numeric_bundle import check
            asyncio.run(check(fresh / stage.name, Path(tempfile.gettempdir())))
        if with_audio:
            audio = fresh / stage.name / 'features'
            for name in ('ffmpeg.exe', 'ffplay.exe'):
                subprocess.run([str(audio / name), '-version'], cwd=audio, check=True, timeout=10,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            result = subprocess.check_output([str(audio / 'ffmpeg.exe'), '-hide_banner', '-encoders'], cwd=audio, timeout=10)
            assert b'libopus' in result
            print('EXTRACTED_AUDIO_ASSETS_OK')
        if with_drop:
            resolver = fresh / stage.name / 'features/resolve.exe'
            no_args = subprocess.run([str(resolver)], cwd=resolver.parent, capture_output=True, timeout=10)
            assert no_args.returncode == 2, no_args.returncode
            print('EXTRACTED_DROP_RESOLVER_OK')
        if args.engine_check:
            from probe_tls_engine import verify
            asyncio.run(verify(managed=True, extracted=fresh / stage.name))
            asyncio.run(verify(managed=True, extracted=fresh / stage.name, direct=True))
        publish_candidate(pending, archive)
        print(f'BUNDLE_OK {archive} files={members}')


def compile_resolver(output):
    clang = Path('C:/Program Files/Windhawk/Compiler/bin/clang++.exe')
    subprocess.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
                    '-municode', '-static', str(ROOT / 'tools/rtc_drop_shell.cpp'), '-lole32',
                    '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi', '-o', str(output)],
                   check=True, timeout=60)


def compile_volume(output):
    clang = Path('C:/Program Files/Windhawk/Compiler/bin/clang++.exe')
    subprocess.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
                    '-municode', '-static', '-Wall', '-Wextra', '-Werror',
                    str(ROOT / 'tools/rtc_audio_volume.cpp'), '-lole32', '-luuid', '-o', str(output)],
                   check=True, timeout=60)


def check_extracted(stage):
    try:
        Lan.setUpClass()
        case = Lan()
        case.channels = None
        config = case.config('310000001', 0, '310000002', 41999)
        path = case.root / 'config.json'
        path.write_text(json.dumps(config), encoding='ascii')
        result = subprocess.run([str(stage / 'runtime/python.exe'), '-B', str(stage / 'lan_backend.py'), str(path)],
                                cwd=stage, input=bytes([81, 85, 73, 84, 10]), capture_output=True, timeout=10, check=True)
        assert b'READY' in result.stdout.splitlines(), result.stderr
        print('EXTRACTED_BACKEND_READY clean_exit=1')
    finally:
        Lan.doClassCleanups()


if __name__ == '__main__':
    main()
