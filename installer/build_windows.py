"""Build the Windows installer for Hermes Remote (Windows 2026.12.21.163).

The installer payload is assembled from the repository sources plus the clean
runtime assets that live next to an existing install (runtime/, viewer/,
features/, engine/). Build outputs and secrets are never committed; this script
requires Inno Setup 6 and an existing runtime asset root.

Usage:
    python installer/build_windows.py [--runtime-root C:/rtc-numeric/RemoteClientLanTrial]
                                      [--version 2026.12.21.163] [--keep-stage]
"""
import argparse
import hashlib
import os
import re
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN_SRC = ROOT / 'spikes' / 'windows-client-lan'
TOOLS = ROOT / 'tools'
INST = Path(__file__).resolve().parent / 'windows'
DIST = ROOT / 'dist'
DEFAULT_VERSION = '2026.12.21.163'
GATEWAY_FP = '3561e999ccba25e924cdbb22668740ea59b4647fd446dc9f07bc884988fea497'
ISCC = Path(r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')

APP_FILES = [
    'BACKEND.md', 'UI.md',
    'rtc-lan-auth9.exe',
    'lan_auto_auth.py', 'lan_auto_identity.py', 'lan_backend.py',
    'lan_discovery.py', 'lan_engine.py',
    'lan_numeric_backend.py', 'lan_numeric_bridge.py', 'lan_numeric_ipc.py',
    'lan_numeric_state.py', 'nat_map.py',
    'relay-nodes.txt', 'directory-auth.txt', 'relay-auth.txt',
    'rtc_account.py', 'rtc_account_client.py', 'rtc_android_gateway.py',
    'rtc_directory.py', 'rtc_mobile_console.py', 'rtc_mobile_files.py',
    'rtc_relay.py', 'rtc_remote_update.py', 'rtc_turn.py', 'rtc_wake.py',
    'udp_tunnel.py',
]

APP_DIRS = {
    'features': {
        'clipboard_file_session.py', 'clipboard_filewire.py', 'clipboard_text.py',
        'clipboard_virtual.dll', 'ffmpeg.exe', 'ffplay.exe', 'resolve.exe',
        'rtc_audio.py', 'rtc_audio_capture.exe', 'rtc_audio_volume.exe',
        'rtc_drop.py', 'rtc_drop_reverse.py', 'rtc_drop_session.py',
    },
    'engine/tools': {
        'ViGEmClient.dll', 'capture_pool.py', 'codec_fallback.py',
        'display_scale.py', 'display_topology.py', 'input_server.py',
        'input_supervisor.py', 'native_stream.py', 'rtc_gamepad.py',
        'rtc_logs.py', 'vdd_ctl.py', 'warm_cursor.py', 'warm_input.py',
        'warm_route.py',
    },
    'viewer': {
        'RtcFileManager.exe', 'avcodec-63.dll', 'avdevice-63.dll',
        'avfilter-12.dll', 'avformat-63.dll', 'avutil-61.dll',
        'ffdec_client.exe', 'swresample-7.dll', 'swscale-10.dll',
        'vplenc-combined.exe', 'vplenc-hybrid.exe',
    },
}

SERVICE_PKG_FILES = [
    'headless_host.py', 'lock_desktop.py', 'service_identity_setup.py',
    'install_rtc_service.ps1',
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None):
    print('>', ' '.join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=str(cwd or ROOT), check=True)


def compile_windows():
    py = sys.executable
    run([py, '-B', 'build.py'], cwd=WIN_SRC)
    # build.py builds the UI exe; compile the service host with the same csc settings.
    sys.path.insert(0, str(WIN_SRC))
    import build as win_build  # noqa: E402
    win_build.compile_exe(WIN_SRC / 'out' / 'RtcSystemService.exe', 'RtcSystemService',
                          ['RtcSystemService.cs'], 'winexe')


def build_stage(runtime_root: Path, stage: Path, version: str):
    app = stage / 'app'
    payload = stage / 'payload'
    for d in (app / 'runtime', app / 'features', app / 'viewer', app / 'engine' / 'tools',
              payload / 'service-pkg', payload / 'gateway'):
        d.mkdir(parents=True, exist_ok=True)

    ui_exe = WIN_SRC / 'out' / 'RemoteClientLanTrial.exe'
    text = ui_exe.read_bytes().decode('utf-16le', 'ignore')
    if version not in text:
        raise SystemExit(f'UI exe does not embed version {version}')
    shutil.copy2(ui_exe, app / 'RemoteClientLanTrial.exe')
    shutil.copy2(WIN_SRC / 'out' / 'RtcSystemService.exe', app / 'RtcSystemService.exe')
    shutil.copy2(WIN_SRC / 'out' / 'RtcSystemService.exe', payload / 'service-pkg' / 'RtcSystemService.exe')
    shutil.copy2(WIN_SRC / 'firewall_setup.ps1', app / 'firewall_setup.ps1')

    for name in APP_FILES:
        src = runtime_root / name
        if not src.is_file():
            raise SystemExit('missing runtime file: ' + str(src))
        shutil.copy2(src, app / name)

    for rel, names in APP_DIRS.items():
        src_dir = runtime_root / rel
        dst_dir = app / rel
        dst_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(names):
            src = src_dir / name
            if not src.is_file():
                raise SystemExit('missing runtime asset: ' + str(src))
            shutil.copy2(src, dst_dir / name)

    # Python embeddable runtime: copy everything except caches.
    src_runtime = runtime_root / 'runtime'
    for dp, ds, fs in os.walk(src_runtime):
        ds[:] = [d for d in ds if d != '__pycache__']
        rel = Path(dp).relative_to(src_runtime)
        (app / 'runtime' / rel).mkdir(parents=True, exist_ok=True)
        for f in fs:
            shutil.copy2(Path(dp) / f, app / 'runtime' / rel / f)

    for name in SERVICE_PKG_FILES:
        src = TOOLS / name
        if not src.is_file():
            raise SystemExit('missing service package file: ' + str(src))
        shutil.copy2(src, payload / 'service-pkg' / name)
    shutil.copy2(INST / 'install_service.ps1', payload / 'install_service.ps1')
    shutil.copy2(INST / 'uninstall_service.ps1', app / 'uninstall_service.ps1')
    shutil.copy2(WIN_SRC / 'install_rtc_service.ps1' if (WIN_SRC / 'install_rtc_service.ps1').is_file() else TOOLS / 'install_rtc_service.ps1',
                 payload / 'service-pkg' / 'install_rtc_service.ps1')

    # Gateway TLS material is shared by the Android client's pinned fingerprint.
    gateway_src = Path(os.environ.get('RTC_GATEWAY_DIR', r'C:\ProgramData\HermesRtc\android-gateway'))
    cert_pem = (gateway_src / 'cert.pem').read_bytes()
    fp = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem.decode('ascii'))).hexdigest()
    if fp != GATEWAY_FP:
        raise SystemExit('gateway certificate does not match Android GATEWAY_FP')
    shutil.copy2(gateway_src / 'cert.pem', payload / 'gateway' / 'cert.pem')
    shutil.copy2(gateway_src / 'key.pem', payload / 'gateway' / 'key.pem')

    # Small validation of the embedded Python runtime.
    run([app / 'runtime' / 'python.exe', '-c', 'import cryptography, win32crypt, win32file, ssl; print("RUNTIME_OK")'], cwd=app)
    (app / '使用说明.txt').write_text(
        'Hermes 远控（Windows 2026.12.21.163）\n'
        '1. 双击桌面「Hermes 远控」打开主面板。\n'
        '2. 面板会显示本机设备码；在另一台电脑或手机「远控」中输入设备码和密码即可连接。\n'
        '3. 电脑锁屏、注销或停在登录界面时，后台服务仍可接受连接。\n'
        '4. 卸载程序默认保留设备身份和连接记录（C:\\ProgramData\\HermesRtc 与当前用户数据）；'
        '如需彻底清除请手动删除相关目录。\n', encoding='utf-8-sig')
    return app, payload


def write_iss(stage: Path, version: str, out_exe: Path, keep_stage: bool):
    iss = stage.parent / 'HermesRemote.iss'
    app_dir = str(stage / 'app').replace('/', '\\')
    payload_dir = str(stage / 'payload').replace('/', '\\')
    out_dir = str(out_exe.parent).replace('/', '\\')
    base = out_exe.stem
    icon = str(WIN_SRC / 'app.ico').replace('/', '\\')
    # Inno Setup script. Paths are absolute inside the local build tree.
    content = f'''#define MyAppName "Hermes 远控"
#define MyAppVersion "{version}"
#define MyAppPublisher "Hermes"
#define MyAppExeName "RemoteClientLanTrial.exe"

[Setup]
AppId={{{{A6B6C30F-7D0A-4C5B-9E2B-1A6D8E0F4C21}}}}
AppName={{#MyAppName}}
AppVersion={{#MyAppVersion}}
AppVerName={{#MyAppName}} {{#MyAppVersion}}
AppPublisher={{#MyAppPublisher}}
DefaultDirName={{autopf}}\\HermesRemote
DefaultGroupName={{#MyAppName}}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={out_dir}
OutputBaseFilename={base}
SetupIconFile={icon}
UninstallDisplayIcon={{app}}\\{{#MyAppExeName}}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
Name: "launchapp"; Description: "Launch Hermes Remote after installation"; GroupDescription: "After installation:"; Flags: unchecked

[Files]
Source: "{app_dir}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{payload_dir}\\*"; DestDir: "{{app}}\\_payload"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{autoprograms}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; WorkingDir: "{{app}}"; Comment: "Hermes 远控"
Name: "{{autodesktop}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; WorkingDir: "{{app}}"; Tasks: desktopicon
Name: "{{autoprograms}}\\卸载 Hermes 远控"; Filename: "{{uninstallexe}}"

[Run]
Filename: "{{app}}\\{{#MyAppExeName}}"; Description: "Launch Hermes Remote"; Flags: nowait postinstall skipifsilent; Tasks: launchapp

[UninstallRun]
Filename: "{{sys}}\\WindowsPowerShell\\v1.0\\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{{app}}\\uninstall_service.ps1"" -AppDir ""{{app}}"""; Flags: runhidden waituntilterminated; RunOnceId: "HermesRemoteStopService"

[Code]
function RunServiceInstall(): Integer;
var
  ResultCode: Integer;
  Params: String;
begin
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{{app}}\\_payload\\install_service.ps1') +
            '" -AppRoot "' + ExpandConstant('{{app}}') +
            '" -PayloadDir "' + ExpandConstant('{{app}}\\_payload') + '"';
  if not Exec(ExpandConstant('{{sys}}\\WindowsPowerShell\\v1.0\\powershell.exe'), Params,
              ExpandConstant('{{app}}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := -1
  else
    Result := ResultCode;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    if ExpandConstant('{{param:SKIPSERVICE|0}}') <> '1' then
    begin
      if RunServiceInstall() <> 0 then
        MsgBox('后台服务安装失败。请查看 C:\\ProgramData\\HermesRtc\\install.log，或重新运行安装程序。',
               mbError, MB_OK);
    end;
  end;
end;
'''
    iss.write_text(content, encoding='utf-8-sig')
    return iss


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runtime-root', default=os.environ.get('RTC_RUNTIME_ROOT', r'C:\rtc-numeric\RemoteClientLanTrial'))
    ap.add_argument('--version', default=DEFAULT_VERSION)
    ap.add_argument('--output', default='')
    ap.add_argument('--keep-stage', action='store_true')
    args = ap.parse_args()
    runtime_root = Path(args.runtime_root)
    DIST.mkdir(exist_ok=True)
    stage = Path(os.environ.get('RTC_INSTALLER_STAGE', str(INST / 'out' / 'stage')))
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    compile_windows()
    build_stage(runtime_root, stage, args.version)
    out_exe = Path(args.output) if args.output else (DIST / f'HermesRemote-Setup-{args.version}.exe')
    iss = write_iss(stage, args.version, out_exe, args.keep_stage)
    if not ISCC.is_file():
        raise SystemExit('Inno Setup ISCC.exe not found: ' + str(ISCC))
    run([ISCC, f'/Qp', iss])
    if not out_exe.is_file():
        raise SystemExit('installer output missing: ' + str(out_exe))
    print('INSTALLER_OK', out_exe, out_exe.stat().st_size, sha256(out_exe)[:16])
    if not args.keep_stage:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == '__main__':
    main()
