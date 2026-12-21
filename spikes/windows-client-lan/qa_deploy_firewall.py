"""Deploy the product's own firewall setup to both test machines and prove it works."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

SCRIPT = HERE / 'firewall_setup.ps1'
ROOT = 'C:/rtc-numeric'
APP = ROOT + '/RemoteClientLanTrial'

BAT = (
    '@echo off\r\n'
    'setlocal\r\n'
    'cd /d "%~dp0RemoteClientLanTrial"\r\n'
    'if exist "%~dp0RemoteClientLanTrial\\firewall.ok" goto run\r\n'
    'echo 首次运行需要一次管理员授权，用来放行防火墙，之后不再询问。\r\n'
    'powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -Wait '
    '-ArgumentList \'-NoProfile\',\'-ExecutionPolicy\',\'Bypass\',\'-File\',\'%~dp0RemoteClientLanTrial\\firewall_setup.ps1\''
    ',\'-AppDir\',\'%~dp0RemoteClientLanTrial\'"\r\n'
    ':run\r\n'
    'start "" "%~dp0RemoteClientLanTrial\\RemoteClientLanTrial.exe"\r\n'
)


def run(remote, name, ip):
    saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
    try:
        if remote:
            S.PEER_NAME, S.PEER = name, ip
            S.DEST = 'Administrator@' + ip
            S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
        if remote:
            S.upload([SCRIPT], APP)
        else:
            import shutil
            shutil.copy2(SCRIPT, Path(APP) / SCRIPT.name)
        payload = BAT.replace("'", "''")
        S.ps(f"[IO.File]::WriteAllText('{ROOT}/开始.bat', '{payload}', [Text.Encoding]::GetEncoding(936))", remote=remote)
        done = S.ps(f"powershell.exe -NoProfile -ExecutionPolicy Bypass -File '{APP}/firewall_setup.ps1' -AppDir '{APP}'",
                    remote=remote)
        print(name, 'setup:', done.strip()[-140:], flush=True)
        state = S.ps("'rules=' + @(Get-NetFirewallRule -DisplayName 'HermesRemoteClient-*' -ErrorAction SilentlyContinue).Count + "
                     "' marker=' + (Test-Path '" + APP + "/firewall.ok') + "
                     "' bat=' + (Test-Path '" + ROOT + "/开始.bat')", remote=remote).replace('\r', '')
        print(name, 'state:', state, flush=True)
    finally:
        S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved


run(False, 'xj-f', '192.168.6.2')
run(True, '126k-47lp', '192.168.6.146')
