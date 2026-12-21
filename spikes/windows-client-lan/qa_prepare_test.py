"""Prepare a stable, firewall-ready trial copy of the candidate on xj-f and 126k for manual testing."""
import hashlib
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

ZIP = HERE / 'out/RemoteClientLanTrial-S9.1-nine-digit-clipboard-teardown-internal-qa.zip'
SHA = hashlib.sha256(ZIP.read_bytes()).hexdigest()
DEST = 'C:/rtc-numeric'
RULE = 'Hermes-Rtc-Numeric-Stable'

FIREWALL = (
    "function Set-QaRule($n,$p){ Remove-NetFirewallRule -Name $n -ErrorAction SilentlyContinue; "
    "New-NetFirewallRule -Name $n -DisplayName $n -Enabled True -Direction Inbound -Action Allow "
    "-Program $p -Profile Any | Out-Null }; "
)
PATH_PURGE = (
    "Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object { "
    "$a=$_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; "
    "if ($a -and $a.Program -and ($a.Program -match 'rtc-numeric')) { $_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue } }; "
)


def prep(remote, name, ip):
    saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
    try:
        if remote:
            S.PEER_NAME, S.PEER = name, ip
            S.DEST = 'Administrator@' + ip
            S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
        S.ps(f"if (Test-Path '{DEST}') {{ Remove-Item -LiteralPath '{DEST}' -Recurse -Force }}; "
             f"New-Item -ItemType Directory -Path '{DEST}' | Out-Null", remote=remote)
        if remote:
            S.upload([ZIP], DEST)
            S.ps(f"Expand-Archive -LiteralPath '{DEST}/{ZIP.name}' -DestinationPath '{DEST}' -Force; "
                 f"Remove-Item -LiteralPath '{DEST}/{ZIP.name}' -Force", remote=True)
        else:
            with zipfile.ZipFile(ZIP) as z:
                z.extractall(DEST)
        app = DEST + '/RemoteClientLanTrial'
        bat = (f'@echo off\r\ncd /d {DEST}\r\nstart "" "{app}/RemoteClientLanTrial.exe"\r\n').replace('/', chr(92))
        S.ps(f"[IO.File]::WriteAllText('{DEST}/开始.bat', @'\n{bat}\n'@, [Text.Encoding]::GetEncoding(936))", remote=remote)
        script = (FIREWALL +
                  f"Set-QaRule '{RULE}' '{(app + '/runtime/python.exe').replace('/', chr(92))}'; "
                  f"Set-QaRule '{RULE}-broker' '{(app + '/rtc-lan-auth9.exe').replace('/', chr(92))}'; " +
                  PATH_PURGE + "'FW_OK'")
        print(name, 'firewall', S.ps(script, remote=remote)[-40:], flush=True)
        code = S.ps("(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' "
                    "-ErrorAction SilentlyContinue | Select-Object -First 1 | Get-Content -Raw | ConvertFrom-Json).device_code",
                    remote=remote).strip()
        exe = S.ps(f"(Test-Path '{app}/RemoteClientLanTrial.exe'); (Get-ChildItem '{DEST}' -ErrorAction SilentlyContinue | Measure-Object).Count",
                   remote=remote).replace('\r', '').split('\n')
        print(name, 'code', code or '(未生成)', 'exe', exe, flush=True)
    finally:
        S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved


print('SHA', SHA, flush=True)
prep(False, 'xj-f', '192.168.6.2')
prep(True, '126k-47lp', '192.168.6.146')
