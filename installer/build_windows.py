"""Build the Windows desktop installer for 远控 (yuankong desktop).

The installer payload is assembled from the repository sources plus the clean
runtime assets that live next to an existing install (runtime/, viewer/,
features/, engine/). Build outputs and secrets are never committed; this script
requires Inno Setup 6 and an existing runtime asset root.

Usage:
    python installer/build_windows.py [--runtime-root C:/rtc-numeric/RemoteClientLanTrial]
                                      [--version 2026.12.21.163] [--keep-stage]
"""
import argparse
import base64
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
DEFAULT_VERSION = '2026.12.23.11'
ISCC = Path(r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')

APP_FILES = [
    'BACKEND.md', 'UI.md',
    'rtc-lan-auth9.exe',
    'lan_auto_auth.py', 'lan_auto_identity.py', 'lan_backend.py',
    'lan_discovery.py', 'lan_engine.py',
    'lan_numeric_backend.py', 'lan_numeric_bridge.py', 'lan_numeric_ipc.py',
    'lan_numeric_state.py', 'nat_map.py',
    'rtc_account_client.py', 'rtc_android_gateway.py',
    'rtc_mobile_files.py', 'rtc_remote_update.py', 'rtc_wake.py',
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

REPO_APP_FILES = {
    'lan_auto_auth.py': WIN_SRC / 'lan_auto_auth.py',
    'lan_auto_identity.py': WIN_SRC / 'lan_auto_identity.py',
    'lan_discovery.py': WIN_SRC / 'lan_discovery.py',
    'lan_engine.py': WIN_SRC / 'lan_engine.py',
    'lan_numeric_backend.py': WIN_SRC / 'lan_numeric_backend.py',
    'lan_numeric_bridge.py': WIN_SRC / 'lan_numeric_bridge.py',
    'lan_numeric_ipc.py': WIN_SRC / 'lan_numeric_ipc.py',
    'lan_numeric_state.py': WIN_SRC / 'lan_numeric_state.py',
    'nat_map.py': WIN_SRC / 'nat_map.py',
    'udp_tunnel.py': WIN_SRC / 'udp_tunnel.py',
    'rtc_android_gateway.py': TOOLS / 'rtc_android_gateway.py',
    'rtc_server_config.py': TOOLS / 'rtc_server_config.py',
    'rtc_apply_server.py': TOOLS / 'rtc_apply_server.py',
    'rtc_account_client.py': TOOLS / 'rtc_account_client.py',
    'rtc_mobile_files.py': TOOLS / 'rtc_mobile_files.py',
    'rtc_remote_update.py': TOOLS / 'rtc_remote_update.py',
    'rtc_wake.py': TOOLS / 'rtc_wake.py',
    'engine/tools/input_server.py': TOOLS / 'input_server.py',
    'engine/tools/input_supervisor.py': TOOLS / 'input_supervisor.py',
    'engine/tools/native_stream.py': TOOLS / 'native_stream.py',
    'engine/tools/rtc_logs.py': TOOLS / 'rtc_logs.py',
    'features/clipboard_text.py': TOOLS / 'clipboard_text.py',
    'features/clipboard_virtual.dll': TOOLS / 'clipboard_virtual.dll',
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
              payload / 'service-pkg'):
        d.mkdir(parents=True, exist_ok=True)

    ui_exe = WIN_SRC / 'out' / 'RemoteClientLanTrial.exe'
    text = ui_exe.read_bytes().decode('utf-16le', 'ignore')
    if version not in text:
        raise SystemExit(f'UI exe does not embed version {version}')
    shutil.copy2(ui_exe, app / 'yuankong-desktop.exe')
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

    for name, src in REPO_APP_FILES.items():
        src = Path(src)
        if not src.is_file():
            raise SystemExit('missing repo app file: ' + str(src))
        dst = app / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    for name in SERVICE_PKG_FILES:
        src = TOOLS / name
        if not src.is_file():
            raise SystemExit('missing service package file: ' + str(src))
        shutil.copy2(src, payload / 'service-pkg' / name)
    shutil.copy2(INST / 'install_service.ps1', payload / 'install_service.ps1')
    shutil.copy2(INST / 'uninstall_service.ps1', app / 'uninstall_service.ps1')
    shutil.copy2(WIN_SRC / 'install_rtc_service.ps1' if (WIN_SRC / 'install_rtc_service.ps1').is_file() else TOOLS / 'install_rtc_service.ps1',
                 payload / 'service-pkg' / 'install_rtc_service.ps1')

    # Small validation of the embedded Python runtime.
    run([app / 'runtime' / 'python.exe', '-c', 'import cryptography, win32crypt, win32file, ssl; print("RUNTIME_OK")'], cwd=app)
    (app / '使用说明.txt').write_text(
        '远控（Windows ' + version + '）\n'
        '1. 双击桌面「远控」打开主面板。\n'
        '2. 默认是局域网工具：无需任何中心服务器，直接填写对方设备码或对方内网 IP 即可连接。\n'
        '3. 跨网络使用时，请先部署独立的远控服务端；然后在「设置 → 自定义服务器」粘贴服务器邀请码（或填写地址和访问令牌）。\n'
        '4. 手机端连接需要先给 Windows 端配置自定义服务器（会下载该服务器的手机网关证书）。\n'
        '5. 电脑锁屏、注销或停在登录界面时，后台服务仍可接受连接。\n'
        '6. 账号同步是可选项，仅用于在手机和电脑间同步连接历史和密码，必须配置自定义服务器后使用；局域网直连不需要账号。\n'
        '7. 卸载程序默认保留设备身份和连接记录（C:\\ProgramData\\yuankong 与当前用户数据）；'
        '如需彻底清除请手动删除相关目录。\n', encoding='utf-8-sig')
    return app, payload


def write_iss(stage: Path, version: str, out_exe: Path, keep_stage: bool):
    iss = stage.parent / 'yuankong-desktop.iss'
    app_dir = str(stage / 'app').replace('/', '\\')
    payload_dir = str(stage / 'payload').replace('/', '\\')
    out_dir = str(out_exe.parent).replace('/', '\\')
    base = out_exe.stem
    icon = str(WIN_SRC / 'app.ico').replace('/', '\\')
    # Inno Setup script. Paths are absolute inside the local build tree.
    stop_script = (
        "$ErrorActionPreference='SilentlyContinue'\n"
        "Stop-Service yuankong-service -Force\n"
        "Stop-Process -Name yuankong-desktop,ffdec_client,vplenc-combined -Force -ErrorAction SilentlyContinue\n"
        "for($i=0;$i -lt 25;$i++){\n"
        "  $p=Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like 'C:\\\\Program Files\\\\yuankong\\\\*' }\n"
        "  if(-not $p){ break }\n"
        "  $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\n"
        "  Start-Sleep -Milliseconds 300\n"
        "}\n"
    )
    while chr(92) + chr(92) in stop_script:
        stop_script = stop_script.replace(chr(92) + chr(92), chr(92))
    stop_encoded = base64.b64encode(stop_script.encode('utf-16le')).decode('ascii')
    content = f'''#define MyAppName "远控"
#define MyAppVersion "{version}"
#define MyAppPublisher "yuankong"
#define MyAppExeName "yuankong-desktop.exe"

[Setup]
AppId={{{{E3F1C7A2-9B4D-4E6F-8A31-7C2D5B9E4F10}}}}
AppName={{#MyAppName}}
AppVersion={{#MyAppVersion}}
AppVerName={{#MyAppName}} {{#MyAppVersion}}
AppPublisher={{#MyAppPublisher}}
UninstallDisplayName={{#MyAppName}}
DefaultDirName={{autopf}}\\yuankong
DefaultGroupName={{#MyAppName}}
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableDirPage=yes
SetupLogging=yes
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
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："
Name: "launchapp"; Description: "安装完成后启动远控"; GroupDescription: "安装完成后："

[InstallDelete]
Type: files; Name: "{{autodesktop}}\\远控桌面端.lnk"
Type: files; Name: "{{userdesktop}}\\远控桌面端.lnk"
Type: files; Name: "{{autoprograms}}\\远控桌面端.lnk"
Type: files; Name: "{{userprograms}}\\远控桌面端.lnk"
Type: files; Name: "{{autoprograms}}\\卸载 远控桌面端.lnk"

[Files]
Source: "{app_dir}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{payload_dir}\\*"; DestDir: "{{app}}\\_payload"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{autoprograms}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; WorkingDir: "{{app}}"; Comment: "远控"
Name: "{{autodesktop}}\\{{#MyAppName}}"; Filename: "{{app}}\\{{#MyAppExeName}}"; WorkingDir: "{{app}}"; Tasks: desktopicon
Name: "{{autoprograms}}\\卸载 远控"; Filename: "{{uninstallexe}}"

[Run]
Filename: "{{app}}\\{{#MyAppExeName}}"; Description: "启动远控"; Flags: nowait postinstall skipifsilent; Tasks: launchapp

[UninstallRun]
Filename: "{{sys}}\\WindowsPowerShell\\v1.0\\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{{app}}\\uninstall_service.ps1"" -AppDir ""{{app}}"""; Flags: runhidden waituntilterminated; RunOnceId: "yuankong_client_stop_service"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{{sys}}\\WindowsPowerShell\\v1.0\\powershell.exe'),
       '-NoProfile -ExecutionPolicy Bypass -EncodedCommand {stop_encoded}',
       '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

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
        MsgBox('后台服务安装失败。请查看 C:\\ProgramData\\yuankong\\install.log，或重新运行安装程序。',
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
    out_exe = Path(args.output) if args.output else (DIST / f'yuankong-desktop-setup-{args.version}.exe')
    iss = write_iss(stage, args.version, out_exe, args.keep_stage)
    lang_src = ROOT / 'installer' / 'shared' / 'ChineseSimplified.isl'
    (iss.parent / 'ChineseSimplified.isl').write_bytes(lang_src.read_bytes())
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
