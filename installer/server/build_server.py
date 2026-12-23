"""Build the standalone 远控服务端 (yuankong server) installer (Windows).

Stage layout (installed to Program Files\\yuankong-server):
  runtime/                  embedded Python runtime (from an existing install)
  rtc_server.py             supervisor + /rtc-config + HTTP router
  rtc_server_init.py        config/cert generator
  rtc_directory.py          directory service
  rtc_relay.py              relay service
  rtc_account.py            account service
  RtcSystemService.exe      Windows service host (yuankong-server)
  install_server.ps1        config generation + service registration
  uninstall_server.ps1
  show_access_token.py / show-access-token.bat / show-logs.bat / 管理后台.bat
  admin.html / admin_open.py (本机后台管理界面，仅 127.0.0.1)
  Caddyfile.example / README-server.txt

Usage:
    python installer/server/build_server.py [--version 2026.12.22.1] [--keep-stage]
"""
import argparse
import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / 'server'
WIN_SRC = ROOT / 'spikes' / 'windows-client-lan'
TOOLS = ROOT / 'tools'
INST = Path(__file__).resolve().parent
DIST = ROOT / 'dist'
DEFAULT_VERSION = '2026.12.23.11'
ISCC = Path(r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe')


def run(cmd, cwd=None):
    print('>', ' '.join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=str(cwd or ROOT), check=True)


def build_stage(runtime_root: Path, stage: Path):
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    uploads = {
        SERVER / 'rtc_server.py': stage / 'rtc_server.py',
        SERVER / 'rtc_server_init.py': stage / 'rtc_server_init.py',
        SERVER / 'rtc_server_net.py': stage / 'rtc_server_net.py',
        SERVER / 'show_access_token.py': stage / 'show_access_token.py',
        SERVER / 'show-access-token.bat': stage / 'show-access-token.bat',
        SERVER / 'show-logs.bat': stage / 'show-logs.bat',
        SERVER / 'admin.html': stage / 'admin.html',
        SERVER / 'admin_open.py': stage / 'admin_open.py',
        SERVER / '管理后台.bat': stage / '管理后台.bat',
        SERVER / 'install_server.ps1': stage / 'install_server.ps1',
        SERVER / 'uninstall_server.ps1': stage / 'uninstall_server.ps1',
        SERVER / 'Caddyfile.example': stage / 'Caddyfile.example',
        SERVER / 'README-server.txt': stage / 'README-server.txt',
        WIN_SRC / 'rtc_directory.py': stage / 'rtc_directory.py',
        WIN_SRC / 'rtc_relay.py': stage / 'rtc_relay.py',
        TOOLS / 'rtc_account.py': stage / 'rtc_account.py',
        WIN_SRC / 'out' / 'RtcSystemService.exe': stage / 'RtcSystemService.exe',
    }
    for src, dst in uploads.items():
        if not src.is_file():
            raise SystemExit('missing server payload file: ' + str(src))
        shutil.copy2(src, dst)
    # Python runtime without caches.
    src_runtime = runtime_root / 'runtime'
    for dp, ds, fs in os.walk(src_runtime):
        ds[:] = [d for d in ds if d != '__pycache__']
        rel = Path(dp).relative_to(src_runtime)
        (stage / 'runtime' / rel).mkdir(parents=True, exist_ok=True)
        for f in fs:
            shutil.copy2(Path(dp) / f, stage / 'runtime' / rel / f)
    run([stage / 'runtime' / 'python.exe', '-c',
         'import cryptography, ssl; print("SERVER_RUNTIME_OK")'], cwd=stage)


def write_iss(stage: Path, version: str, out_exe: Path):
    out_dir = str(out_exe.parent).replace('/', '\\')
    stage_dir = str(stage).replace('/', '\\')
    base = out_exe.stem
    stop_script = (
        "$ErrorActionPreference='SilentlyContinue'\n"
        "Stop-Service yuankong-server -Force\n"
        "for($i=0;$i -lt 25;$i++){\n"
        "  $p=Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like 'C:\\\\Program Files\\\\yuankong-server\\\\*' }\n"
        "  if(-not $p){ break }\n"
        "  $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\n"
        "  Start-Sleep -Milliseconds 300\n"
        "}\n"
    )
    while chr(92) + chr(92) in stop_script:
        stop_script = stop_script.replace(chr(92) + chr(92), chr(92))
    stop_encoded = base64.b64encode(stop_script.encode('utf-16le')).decode('ascii')
    content = f'''#define MyAppName "远控服务端"
#define MyAppVersion "{version}"
#define MyAppPublisher "yuankong"

[Setup]
AppId={{{{F4D2B8A1-6C3E-4A9D-B7F2-8E1C5A0D6B34}}}}
AppName={{#MyAppName}}
AppVersion={{#MyAppVersion}}
AppVerName={{#MyAppName}} {{#MyAppVersion}}
AppPublisher={{#MyAppPublisher}}
UninstallDisplayName={{#MyAppName}}
DefaultDirName={{autopf}}\\\\yuankong-server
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
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Files]
Source: "{stage_dir}\\\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{{autoprograms}}\\远控服务端管理后台"; Filename: "{{app}}\\\\管理后台.bat"; WorkingDir: "{{app}}"; Comment: "打开仅服务器本机可访问的管理后台"
Name: "{{autoprograms}}\\卸载 远控服务端"; Filename: "{{uninstallexe}}"

[Run]
Filename: "{{app}}\\\\管理后台.bat"; Description: "打开服务端管理后台"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{{sys}}\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{{app}}\\\\uninstall_server.ps1"" -AppRoot ""{{app}}"""; Flags: runhidden waituntilterminated; RunOnceId: "yuankong_server_stop_service"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{{sys}}\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe'),
       '-NoProfile -ExecutionPolicy Bypass -EncodedCommand {stop_encoded}',
       '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;

function RunServerInstall(): Integer;
var
  ResultCode: Integer;
  Params: String;
begin
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{{app}}\\\\install_server.ps1') +
            '" -AppRoot "' + ExpandConstant('{{app}}') + '"';
  if not Exec(ExpandConstant('{{sys}}\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe'), Params,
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
      if RunServerInstall() <> 0 then
        MsgBox('服务端初始化或服务安装失败。请查看 C:\\\\ProgramData\\\\yuankong-server\\\\install.log，或重新运行安装程序。',
               mbError, MB_OK);
    end;
  end;
end;
'''
    content = content.replace(chr(92) + chr(92), chr(92))
    iss = stage.parent / 'yuankong-server.iss'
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
    stage = Path(os.environ.get('RTC_SERVER_STAGE', str(INST / 'out' / 'stage')))
    sys.path.insert(0, str(WIN_SRC))
    import build as win_build  # noqa: E402
    win_build.compile_exe(WIN_SRC / 'out' / 'RtcSystemService.exe', 'RtcSystemService',
                          ['RtcSystemService.cs'], 'winexe')
    build_stage(runtime_root, stage)
    out_exe = Path(args.output) if args.output else (DIST / f'yuankong-server-setup-{args.version}.exe')
    iss = write_iss(stage, args.version, out_exe)
    lang_src = ROOT / 'installer' / 'shared' / 'ChineseSimplified.isl'
    (iss.parent / 'ChineseSimplified.isl').write_bytes(lang_src.read_bytes())
    if not ISCC.is_file():
        raise SystemExit('Inno Setup ISCC.exe not found: ' + str(ISCC))
    run([ISCC, '/Qp', iss])
    if not out_exe.is_file():
        raise SystemExit('server installer output missing: ' + str(out_exe))
    print('SERVER_INSTALLER_OK', out_exe, out_exe.stat().st_size)
    if not args.keep_stage:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == '__main__':
    main()
