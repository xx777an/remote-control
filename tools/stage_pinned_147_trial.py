"""Versioned 147-only, time-limited foreground diagnostic; leaves daily launcher intact."""
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time

import deploy_s72_trial as d

P = d.PEERS[0]
HOST = d.LOCAL.with_name('s72-pinned-147')
CLIENT = 'C:/rtc/s72-pinned-147'
TASK = 'Hermes-RTC-S72-Pinned147'
PORT = 8857
START = CLIENT + '/start.bat'


def ps(script, peer=None):
    prefix = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
    args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
            base64.b64encode((prefix+script).encode('utf-16-le')).decode()]
    if peer:
        args = ['ssh', *d.base.options(peer), '-o', 'StrictHostKeyChecking=yes', d.base.target(peer), *args]
    return sp.check_output(args, timeout=35, encoding='utf-8', errors='replace').strip()


def stop():
    ps(f"""$t=Get-ScheduledTask | Where-Object TaskName -EQ '{TASK}'
    if ($t) {{ Stop-ScheduledTask -TaskName '{TASK}'; Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false }}
    $r=Get-NetFirewallRule -Name '{TASK}' -ErrorAction SilentlyContinue
    if ($r) {{ $r | Remove-NetFirewallRule }}
    exit 0""")


def stage(viewer):
    if not viewer.joinpath('ffdec_client.exe').is_file() or ps('$env:COMPUTERNAME', P).lower() != P[1].lower():
        raise ValueError('viewer or controller identity mismatch')
    if HOST.exists() or ps(f"(Test-Path -LiteralPath '{CLIENT}').ToString()", P) != 'False':
        raise FileExistsError('trial staging already exists')
    if ps(f"(Get-ScheduledTask | Where-Object TaskName -EQ '{TASK}' | Select-Object -ExpandProperty TaskName)"):
        raise FileExistsError('trial task already exists')
    before = ps(f"(Get-FileHash -LiteralPath 'C:/rtc/{P[3]}').Hash", P)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=35)).isoformat(timespec='seconds')
    ps(d.base.restricted(HOST.as_posix(), 'xj-f'+chr(92)+'Administrator'))
    staged = started = False
    try:
        for name in (*d.NAMES, *d.HOST_ONLY):
            shutil.copyfile(d.base.TOOLS/name, HOST/name)
        for name in ('ca.pem', 'peer.pem', 'peer.key'):
            shutil.copyfile(d.prev.ROOT/name, HOST/name)
        cfg = json.loads((d.prev.ROOT/'session.json').read_text(encoding='utf-8-sig'))
        cfg.update(port=PORT, drop_shell='resolve.exe', drop_pinned=True)
        (HOST/'session.json').write_text(json.dumps(cfg), encoding='ascii')
        sp.run(['C:/Program Files/Windhawk/Compiler/bin/clang++.exe', '-target', 'x86_64-w64-mingw32',
                '-std=c++20', '-fuse-ld=lld', '-municode', '-static', str(d.base.TOOLS/'rtc_drop_shell.cpp'),
                '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi', '-o', str(HOST/'resolve.exe')],
               check=True, timeout=30)
        d.check_bundle(HOST)
        ps(d.base.restricted(CLIENT, P[1]+chr(92)+'Administrator'), P)
        staged = True
        ps(f"""'ca.pem','peer.pem','peer.key' | ForEach-Object {{Copy-Item -LiteralPath ('{d.prev.REMOTE}/'+$_) -Destination '{CLIENT}'}}
        $cfg=Get-Content -LiteralPath '{d.prev.REMOTE}/session.json' -Raw | ConvertFrom-Json
        $cfg.port={PORT}; $cfg | Add-Member -Force -NotePropertyName drop -NotePropertyValue $true
        $cfg | Add-Member -Force -NotePropertyName drop_shell -NotePropertyValue 'resolve.exe'
        $cfg | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath '{CLIENT}/session.json' -Encoding Ascii""", P)
        files = [HOST/n for n in (*d.NAMES, *d.BUNDLE_HELPERS)] + [viewer/'ffdec_client.exe'] + sorted(viewer.glob('*.dll'))
        d.copy_peer(P, files, CLIENT+'/')
        names = ','.join(f"'{CLIENT}/{p.name}'" for p in files)
        actual = ps(f"@({names}) | ForEach-Object {{ (Get-FileHash -LiteralPath $_).Hash }}", P)
        if actual.splitlines() != [d.digest(f) for f in files]:
            raise RuntimeError('controller bundle hash mismatch')
        check = ps(f"& py.exe -3 -E -B {CLIENT}/check_s72_bundle.py {CLIENT}/session.json; if ($LASTEXITCODE) {{throw 'controller bundle failed'}}", P)
        if check != 'S72_CONTROLLER_BUNDLE_PASS':
            raise RuntimeError('controller bundle check missing')
        pyw = sys._base_executable.replace('python.exe', 'pythonw.exe')
        started = True
        ps(f"""$when=[DateTimeOffset]::Parse('{expiry}').LocalDateTime
        $program='{pyw}'; $name='{TASK}'
        New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress {P[0]} -Program $program -Profile Any | Out-Null
        $a=New-ScheduledTaskAction -Execute $program -Argument '"{HOST/'clipboard_session.py'}" listen "{HOST/'session.json'}"' -WorkingDirectory '{HOST}'
        $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
        $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 35) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $name -Action $a -Principal $p -Settings $s | Out-Null
        Start-ScheduledTask -TaskName $name""")
        log = HOST/'status.log'
        for _ in range(40):
            if log.exists() and 'S61_LISTENING' in log.read_text():
                break
            time.sleep(.25)
        else:
            raise RuntimeError('listener not ready')
        check = ps(f"& py.exe -3 -B {CLIENT}/clipboard_session.py probe {CLIENT}/session.json; if ($LASTEXITCODE) {{throw 'TLS probe failed'}}", P)
        if check != 'S61_PEER_READY' or 'S61_PROBE_OK' not in log.read_text():
            raise RuntimeError('pinned probe not confirmed at both ends')
        ps(f"""$launch=@'
$ErrorActionPreference='Stop'
if ([DateTimeOffset]::UtcNow -ge [DateTimeOffset]::Parse('{expiry}')) {{ throw 'Trial expired' }}
$env:RTC_REVERSE_DRAG_PINNED='1'
Add-Type -AssemblyName System.Windows.Forms
$r=[Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$w=[int]($r.Width*0.68); $h=[int]($r.Height*0.73)
$x=$r.Left+12; $y=$r.Top+18
& py.exe -3 {CLIENT}/clipboard_session.py view {CLIENT}/session.json -- {CLIENT}/ffdec_client.exe --udp 192.168.6.2:8861 --input 192.168.6.2:8850 --control 192.168.6.2:8860 --cursor-host 192.168.6.2:8851 --cursor-shape host --cursor-mode local --x $x --y $y --w $w --h $h --tearing --seconds 1800 2>&1 | Tee-Object -FilePath '{CLIENT}/run.log'
exit $LASTEXITCODE
'@
$tok=$null; $err=$null; [void][System.Management.Automation.Language.Parser]::ParseInput($launch,[ref]$tok,[ref]$err)
if ($err.Count) {{throw 'trial launcher syntax'}}
[IO.File]::WriteAllText('{CLIENT}/launch.ps1',$launch,[Text.Encoding]::ASCII)
$bat='@powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{CLIENT}/launch.ps1"'+[char]13+[char]10
[IO.File]::WriteAllText('{START}',$bat,[Text.Encoding]::ASCII)
if ([IO.File]::ReadAllText('{START}') -cne $bat -or [IO.File]::ReadAllText('{CLIENT}/launch.ps1') -cne $launch) {{throw 'launcher readback mismatch'}}""", P)
        if ps(f"(Get-FileHash -LiteralPath 'C:/rtc/{P[3]}').Hash", P) != before:
            raise RuntimeError('daily launcher unexpectedly changed')
        if ps(f"(Get-ScheduledTask -TaskName '{TASK}').State") != 'Running':
            raise RuntimeError('listener not running')
        print('TRIAL_READY', START, expiry, 'DAILY_UNCHANGED', flush=True)
    except BaseException:
        if started:
            stop()
        if staged:
            ps(f"Remove-Item -LiteralPath '{CLIENT}' -Recurse -Force", P)
        shutil.rmtree(HOST)
        raise


if __name__ == '__main__':
    if sys.argv[1:] == ['--stop']:
        stop()
    elif len(sys.argv) == 2:
        stage(Path(sys.argv[1]))
    else:
        raise SystemExit('usage: stage_pinned_147_trial.py VIEWER_DIRECTORY | --stop')