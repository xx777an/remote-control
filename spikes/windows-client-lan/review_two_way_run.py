"""Read console lock state and verify that a completed fixture left no resources."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import uuid

from stage_pair_trial import PEER_NAME, REMOTE, ps, upload


def inspect(remote):
    name = 'Hermes-Rtc-InputProbe-' + uuid.uuid4().hex[:8]
    script = Path(__file__).with_name('probe_console_input.ps1')
    with tempfile.TemporaryDirectory() as temp:
        if remote:
            root = REMOTE + '/' + name
            ps(f"New-Item -ItemType Directory -Path '{root}' | Out-Null", remote=True)
        else:
            root = Path(temp).as_posix()
        try:
            if remote:
                upload([script], root)
            else:
                shutil.copy2(script, root)
            result = root + '/result.txt'
            args = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{root}/{script.name}" -Result "{result}"'
            return ps(f"$u=(Get-CimInstance Win32_ComputerSystem).UserName; if(!$u){{throw 'no console user'}}; "
                      f"$a=New-ScheduledTaskAction -Execute powershell.exe -Argument '{args}'; "
                      "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Highest; "
                      f"$n='{name}'; Register-ScheduledTask -TaskName $n -Action $a -Principal $p | Out-Null; "
                      "try {Start-ScheduledTask -TaskName $n; $d=[DateTime]::UtcNow.AddSeconds(12); "
                      f"do {{Start-Sleep -Milliseconds 200}} until ((Test-Path '{result}') -or [DateTime]::UtcNow -gt $d); "
                      f"Get-Content -LiteralPath '{result}' "
                      "} finally {Unregister-ScheduledTask -TaskName $n -Confirm:$false}", remote=remote)
        finally:
            if remote:
                ps(f"Remove-Item -LiteralPath '{root}' -Recurse -Force", remote=True)


def clean_check(remote, info):
    tag = info['tag']
    if not re.fullmatch(r'lan-[0-9a-f]{8}', tag):
        raise ValueError('invalid test run tag')
    path = str(Path(info['remote' if remote else 'local']).parent)
    if Path(path).name != tag:
        raise ValueError('run tag mismatch')
    port = int(info['remote_port' if remote else 'port'])
    return ps(f"$tag='{tag}'; $path='{path}'; "
              "$p=@(Get-CimInstance Win32_Process | Where-Object {($_.ExecutablePath -and $_.ExecutablePath.Contains($tag)) -or "
              "($_.CommandLine -and $_.CommandLine.Contains($tag) -and $_.Name -in 'powershell.exe','python.exe','cmd.exe')}); "
              f"$l=@(Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue); "
              "$r=@(Get-NetFirewallRule -Name ('Hermes-Rtc-Verify-'+$tag) -ErrorAction SilentlyContinue); "
              "$t=@(Get-ScheduledTask -TaskName ('Hermes-Rtc-'+$tag) -ErrorAction SilentlyContinue); "
              '"stage=$(Test-Path -LiteralPath $path) processes=$($p.Count) listeners=$($l.Count) rules=$($r.Count) tasks=$($t.Count)"', remote=remote)


if __name__ == '__main__':
    lines = Path(sys.argv[1]).read_text(encoding='utf-8', errors='replace').splitlines()
    info = next(json.loads(line) for line in lines if line.startswith('{"tag": '))
    if info.get('peer_name', '147') != PEER_NAME:
        raise SystemExit('review peer does not match run metadata')
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [(label, operation, pool.submit(fn, remote))
                for label, remote in [('xj-f', False), (PEER_NAME, True)]
                for operation, fn in [('console', inspect), ('cleanup', lambda side: clean_check(side, info))]]
        for label, operation, job in jobs:
            try:
                print(label, operation, job.result(), flush=True)
            except Exception as e:
                print(label, operation, type(e).__name__, flush=True)
