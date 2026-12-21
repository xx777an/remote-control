"""Read-only state check across xj-f, 126k and 147 before handing over for manual test."""
import hashlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

ZIP = HERE / 'out/RemoteClientLanTrial-S9.1-nine-digit-clipboard-teardown-internal-qa.zip'

checks = {
    'procs': "(Get-Process RemoteClientLanTrial,rtc-lan-auth9,ffdec_client -ErrorAction SilentlyContinue | Measure-Object).Count",
    'stage_dirs': "(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'HermesRtcTrial') -ErrorAction SilentlyContinue | Measure-Object).Count",
    'hermes_rules': "(Get-NetFirewallRule -DisplayName 'Hermes*' -ErrorAction SilentlyContinue | Measure-Object).Count",
    'block_rules': "@(Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object { $a=$_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; $a -and $a.Program -and ($a.Program -match 'hermesrtctrial|RemoteClientLanTrial|rtc-lan-auth9') }).Count",
    'tasks': "@(Get-ScheduledTask -TaskName 'Hermes-Rtc-*' -ErrorAction SilentlyContinue).Count",
    'identity': "@(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' -ErrorAction SilentlyContinue).Count",
    'hostname': "(hostname)",
    'local_entry': "(Select-String -Path 'C:\\rtc\\rtc_launch.ps1' -Pattern 'rtc_v' -ErrorAction SilentlyContinue | Select-Object -First 1).Line",
}
print('ARCHIVE', ZIP.name, hashlib.sha256(ZIP.read_bytes()).hexdigest(), flush=True)
for label, remote, name, ip in (
    ('xj-f', False, 'xj-f', '192.168.6.2'),
    ('126k-47lp', True, '126k-47lp', '192.168.6.146'),
):
    saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
    try:
        if remote:
            S.PEER_NAME, S.PEER = name, ip
            S.DEST = 'Administrator@' + ip
            S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
        out = {}
        for key, script in checks.items():
            if key == 'local_entry' and remote:
                continue
            try:
                out[key] = S.ps(script, remote=remote).strip()[:120]
            except Exception as exc:
                out[key] = 'ERR ' + str(exc)[:80]
        print(label, out, flush=True)
    finally:
        S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved
