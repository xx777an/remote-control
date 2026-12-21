"""Deploy the new client build to the stable test folder and drop the old scripts."""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

EXE = HERE / 'out/RemoteClientLanTrial-numeric.exe'
ROOT = 'C:/rtc-numeric'
APP = ROOT + '/RemoteClientLanTrial'

STALE = ("""$ProgressPreference='SilentlyContinue';
Get-NetFirewallRule -DisplayName 'HermesRemoteClient-*' -ErrorAction SilentlyContinue | ForEach-Object {
  $a = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue;
  if ($a -and $a.Program -and -not (Test-Path -LiteralPath $a.Program)) { $_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue }
}
@(Get-NetFirewallRule -DisplayName 'HermesRemoteClient-*' -ErrorAction SilentlyContinue).Count""")

for remote, name, ip in ((False, 'xj-f', '192.168.6.2'), (True, '126k-47lp', '192.168.6.146')):
    saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
    try:
        if remote:
            S.PEER_NAME, S.PEER = name, ip
            S.DEST = 'Administrator@' + ip
            S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
        if remote:
            S.upload([EXE], APP)
            S.ps(f"if (Test-Path '{ROOT}/开始.bat') {{ Remove-Item '{ROOT}/开始.bat' -Force }}; "
                 f"if (Test-Path '{APP}/firewall_setup.ps1') {{ Remove-Item '{APP}/firewall_setup.ps1' -Force }}", remote=True)
        else:
            shutil.copy2(EXE, Path(APP) / 'RemoteClientLanTrial.exe')
            for stale in (Path(ROOT) / '开始.bat', Path(APP) / 'firewall_setup.ps1'):
                if stale.exists():
                    stale.unlink()
        ready = S.ps(f"$p=Start-Process -FilePath '{APP}/RemoteClientLanTrial.exe' -ArgumentList '--firewall-setup' -Wait -PassThru; "
                     f"'exit=' + $p.ExitCode + ' ' + (Get-Content '{APP}/firewall.ok')", remote=remote)
        print(name, ready.strip()[-90:], flush=True)
        print(name, 'live rules:', S.ps(STALE, remote=remote).strip()[-40:], flush=True)
    finally:
        S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved
