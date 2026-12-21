"""Build the standalone Hermes Remote server installer (Windows).

Stage layout (installed to Program Files\\HermesRemoteServer):
  runtime/                  embedded Python runtime (from an existing install)
  rtc_server.py             supervisor + /rtc-config + HTTP router
  rtc_server_init.py        config/cert generator
  rtc_directory.py          directory service
  rtc_relay.py              relay service
  rtc_account.py            account service
  RtcSystemService.exe      Windows service host (HermesRtcServer)
  install_server.ps1        config generation + service registration
  uninstall_server.ps1
  show_access_token.py / show-access-token.bat
  Caddyfile.example / README-server.txt

Usage:
    python installer/server/build_server.py [--version 2026.12.22.1] [--keep-stage]
"""
import argparse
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
DEFAULT_VERSION = '2026.12.22.1'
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
        SERVER / 'show_access_token.py': stage / 'show_access_token.py',
        SERVER / 'show-access-token.bat': stage / 'show-access-token.bat',
        SERVER / 'install_server.ps1': stage / 'install_server.ps1',
        SERVER / 'uninstall_server.ps1': stage / 'uninstall_server.ps1',
        SERVER / 'Caddyfile.example': stage / 'Caddyfile.example',
        SERVER / 'README-server.txt': stage / 'README-server.txt',
        WIN_SRC / 'rtc_directory.py': stage / 'rtc_directory.py',
        WIN_SRC / 'rtc_relay.py': stage / 'rtc_relay.py',
        TOOLS / 'rtc_account.py': stage / 'rtc_account.py',
        runtime_root / 'RtcSystemService.exe': stage / 'RtcSystemService.exe',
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
    content = f'''#define MyAppName "Hermes 远控服务端"
#define MyAppVersion "{version}"
#define MyAppPublisher "Hermes"

[Setup]
AppId={{{{B7C2E1A4-5D3F-4C6B-8E21-9F7D3A0C5B12}}}}
AppName={{#MyAppName}}
AppVersion={{#MyAppVersion}}
AppVerName={{#MyAppName}} {{#MyAppVersion}}
AppPublisher={{#MyAppPublisher}}
DefaultDirName={{autopf}}\\\\HermesRemoteServer
DisableProgramGroupPage=yes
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
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{stage_dir}\\\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallRun]
Filename: "{{sys}}\\\\WindowsPowerShell\\\\v1.0\\\\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{{app}}\\\\uninstall_server.ps1"" -AppRoot ""{{app}}"""; Flags: runhidden waituntilterminated; RunOnceId: "HermesRemoteServerStop"

[Code]
var
  ServerPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  ServerPage := CreateInputQueryPage(wpSelectDir,
    '服务器配置', '填写客户端访问本服务器的地址',
    '安装后会生成独立的访问令牌和手机网关证书。客户端通过 HTTPS 地址拉取配置。');
  ServerPage.Add('客户端访问地址（例如 https://rtc.example.com:9444）：', False);
  ServerPage.Add('中继公网地址（留空 = 自动使用 域名:9450）：', False);
  ServerPage.Add('服务器名称：', False);
  ServerPage.Values[2] := 'Hermes Remote Server';
  if WizardSilent then
  begin
    ServerPage.Values[0] := ExpandConstant('{{param:PUBLICURL|}}');
    ServerPage.Values[1] := ExpandConstant('{{param:RELAYPUBLIC|}}');
    ServerPage.Values[2] := ExpandConstant('{{param:SERVERNAME|Hermes Remote Server}}');
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = ServerPage.ID) and (not WizardSilent) then
  begin
    if Trim(ServerPage.Values[0]) = '' then
    begin
      MsgBox('请填写客户端访问地址，例如 https://rtc.example.com:9444。', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function RunServerInstall(): Integer;
var
  ResultCode: Integer;
  Params, Url, Relay, SrvName: String;
begin
  if WizardSilent then
  begin
    Url := ExpandConstant('{{param:PUBLICURL|}}');
    Relay := ExpandConstant('{{param:RELAYPUBLIC|}}');
    SrvName := ExpandConstant('{{param:SERVERNAME|Hermes Remote Server}}');
  end
  else
  begin
    Url := Trim(ServerPage.Values[0]);
    Relay := Trim(ServerPage.Values[1]);
    SrvName := Trim(ServerPage.Values[2]);
  end;
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{{app}}\\\\install_server.ps1') +
            '" -AppRoot "' + ExpandConstant('{{app}}') + '" -PublicUrl "' + Url +
            '" -RelayPublic "' + Relay + '" -Name "' + SrvName + '"';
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
        MsgBox('服务端初始化或服务安装失败。请查看 C:\\ProgramData\\HermesRtcServer\\install.log，或重新运行安装程序。',
               mbError, MB_OK);
    end;
  end;
end;
'''
    iss = stage.parent / 'HermesRemoteServer.iss'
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
    build_stage(runtime_root, stage)
    out_exe = Path(args.output) if args.output else (DIST / f'HermesRemoteServer-Setup-{args.version}.exe')
    iss = write_iss(stage, args.version, out_exe)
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
