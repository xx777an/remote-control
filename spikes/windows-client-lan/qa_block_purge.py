"""Does the product setup purge Windows' own per-path Block rules?"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_pair_trial as S

APP = 'C:/rtc-numeric/RemoteClientLanTrial'
PY = (APP + '/runtime/python.exe').replace('/', chr(92))
saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
S.DEST = 'Administrator@192.168.6.146'
S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
try:
    print('inject block:', S.ps(f"New-NetFirewallRule -Name 'SimBlockPython' -DisplayName 'SimBlockPython' -Enabled True "
                               f"-Direction Inbound -Action Block -Program '{PY}' -Profile Any | Out-Null; 'ok'", remote=True).strip())
    print('before:', S.ps("@(Get-NetFirewallRule -Action Block -Enabled True | Where-Object { $a=$_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; $a -and $a.Program -like 'C:\\rtc-numeric*' }).Count", remote=True).strip())
    print('setup:', S.ps(f"powershell.exe -NoProfile -ExecutionPolicy Bypass -File '{APP}/firewall_setup.ps1' -AppDir '{APP}'", remote=True).strip()[-120:])
    print('after:', S.ps("@(Get-NetFirewallRule -Action Block -Enabled True | Where-Object { $a=$_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; $a -and $a.Program -like 'C:\\rtc-numeric*' }).Count", remote=True).strip())
finally:
    S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved
