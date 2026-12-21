"""Recover only an identified, interrupted disposable pair trial, then verify zero residue."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path, PureWindowsPath
import re
import sys

from review_two_way_run import clean_check
from stage_pair_trial import BASE, REMOTE, PEER_NAME, ps


def recover(side, info):
    if info.get('peer_name', '147') != PEER_NAME:
        raise ValueError('cleanup peer does not match run metadata')
    tag = info['tag']
    app = PureWindowsPath(info['remote' if side else 'local'])
    root = PureWindowsPath(REMOTE if side else BASE) / tag
    if not re.fullmatch(r'lan-[0-9a-f]{8}', tag) or app != root / 'RemoteClientLanTrial':
        raise ValueError('not a disposable trial path')
    task = 'Hermes-Rtc-' + tag
    rule = 'Hermes-Rtc-Verify-' + tag
    script = r'''
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $task -Confirm:$false
}
$finish=Join-Path $root 'RemoteClientLanTrial/input-finish.flag'
if (Test-Path (Split-Path $finish)) { Set-Content -LiteralPath $finish 'stop' }
function Trial-Processes {
    Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($root+[char]92,[StringComparison]::OrdinalIgnoreCase)) -or
        ($_.Name -in 'powershell.exe','wscript.exe','cmd.exe','python.exe' -and $_.CommandLine -and $_.CommandLine.Contains($tag))
    }
}
foreach ($p in @(Trial-Processes)) {
    if ($p.ProcessId -ne $PID) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
}
if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
'''
    ps(f"$root='{root}'; $tag='{tag}'; $task='{task}'; $rule='{rule}';\n" + script, remote=side)
    observed = clean_check(side, info)
    if observed != 'stage=False processes=0 listeners=0 rules=0 tasks=0':
        raise RuntimeError(observed)
    return observed


if __name__ == '__main__':
    lines = Path(sys.argv[1]).read_text(encoding='utf-8', errors='replace').splitlines()
    info = next(json.loads(line) for line in lines if line.startswith('{"tag": '))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(recover, side, info) for side in (False, True)]
        for label, job in zip(('xj-f', PEER_NAME), jobs):
            print(label, job.result(), flush=True)
