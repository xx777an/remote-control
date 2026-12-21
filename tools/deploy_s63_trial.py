"""Versioned S6.3 LAN trial, with S6.2 launchers kept as backups."""
import hashlib
import shutil
import subprocess as sp
import time
from pathlib import Path

import deploy_s62_trial as old

ROOT = old.ROOT.with_name('s63-live')
REMOTE = 'C:/rtc/s63-trial'
TASK = 'Hermes-RTC-S63-Trial'
PORT = 8855
ASSETS = ('clipboard_text.py', 'clipboard_session.py', 'clipboard_file_session.py',
          'clipboard_filewire.py', 'clipboard_virtual.dll')


def ps(script, peer=None):
    return old.ps("$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "+script, peer)


def new_python(peer):
    return peer[4].replace(old.REMOTE + '/runtime/', REMOTE + '/runtime/')


def launch_line(peer, original):
    lead = f'& {peer[4]} {old.REMOTE}/clipboard_session.py view {old.REMOTE}/session.json -- '
    updated = f'& {new_python(peer)} {REMOTE}/clipboard_session.py view {REMOTE}/session.json -- '
    if original.count(lead) != 1:
        raise ValueError('unexpected S6.2 launcher')
    guard = f"Test-Path -LiteralPath '{old.REMOTE}/session.json'"
    if original.count(guard) != 1:
        raise ValueError('unexpected S6.2 guard')
    return original.replace(lead, updated).replace(guard, f"Test-Path -LiteralPath '{REMOTE}/session.json'")


def switch(peer, rollback=False):
    p = f'C:/rtc/{peer[3]}'
    if rollback:
        return ps(f"""$p='{p}'; $b=$p+'.pre-s63.bak'; $tmp=$p+'.s63-back';
        if ((Test-Path -LiteralPath $b) -and ([IO.File]::ReadAllText($p).Contains('{REMOTE}/clipboard_session.py'))) {{
          [IO.File]::Copy($b,$tmp,$false); [IO.File]::Replace($tmp,$p,$null);
          if ((Get-FileHash $p).Hash -ne (Get-FileHash $b).Hash) {{throw 'rollback hash mismatch'}}
        }}""", peer)
    lead = f'& {peer[4]} {old.REMOTE}/clipboard_session.py view {old.REMOTE}/session.json -- '
    new = f'& {new_python(peer)} {REMOTE}/clipboard_session.py view {REMOTE}/session.json -- '
    return ps(f"""$p='{p}'; $b=$p+'.pre-s63.bak'; $t=$p+'.s63-stage';
    if ((Test-Path $b) -or (Test-Path $t)) {{throw 'existing backup/stage'}}
    $old=[IO.File]::ReadAllText($p); $lead='{lead}';
    if ([regex]::Matches($old,[regex]::Escape($lead)).Count -ne 1) {{throw 'unexpected launcher'}}
    $guard="Test-Path -LiteralPath '{old.REMOTE}/session.json'";
    if ([regex]::Matches($old,[regex]::Escape($guard)).Count -ne 1) {{throw 'unexpected guard'}}
    $v=$old.Replace($lead,'{new}').Replace($guard,"Test-Path -LiteralPath '{REMOTE}/session.json'");
    $tokens=$null; $errors=$null
    [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
    if ($errors.Count) {{throw 'launcher parse error'}}
    [IO.File]::WriteAllText($t,$v,(New-Object Text.UTF8Encoding($true)))
    [IO.File]::Replace($t,$p,$b)
    if ([IO.File]::ReadAllText($p) -cne $v -or [IO.File]::ReadAllText($b) -cne $old) {{throw 'readback mismatch'}}
    (Get-FileHash $p).Hash; (Get-FileHash C:/rtc/rtc_v32.exe).Hash
    """, peer)


def prior_idle():
    log = old.ROOT/'status.log'
    if log.exists():
        events = [v for v in log.read_text().splitlines() if v in ('S61_SYNC_OPEN', 'S61_SYNC_CLOSED')]
        if events and events[-1] == 'S61_SYNC_OPEN':
            raise RuntimeError('an S6.2 clipboard session is still active')


def main():
    for name in ASSETS:
        assert (old.TOOLS/name).is_file(), name
    prior_idle()
    for p in old.PEERS:
        assert ps('$env:COMPUTERNAME', p).lower() == p[1].lower()
        assert ps(f"(Test-Path '{REMOTE}').ToString()", p) == 'False'
        launch_line(p, ps(f"[IO.File]::ReadAllText('C:/rtc/{p[3]}')", p))
    assert not ROOT.exists()
    ps(old.restricted(ROOT, 'xj-f'+chr(92)+'Administrator'))
    staged = []
    launched = []
    old_stopped = False
    try:
        # Reuse each peer's existing trial cert in restricted destinations.
        for n in ('ca.pem', 'peer.pem', 'peer.key', *ASSETS):
            shutil.copyfile((old.ROOT if n.endswith(('.pem', '.key')) else old.TOOLS)/n, ROOT/n)
        import json
        cfg = json.loads((old.ROOT/'session.json').read_text(encoding='ascii'))
        cfg.update(port=PORT, files=True)
        (ROOT/'session.json').write_text(json.dumps(cfg), encoding='ascii')
        for peer in old.PEERS:
            ps(old.restricted(REMOTE, peer[1]+chr(92)+'Administrator'), peer)
            staged.append(peer)
            ps(f"""'ca.pem','peer.pem','peer.key' | ForEach-Object {{Copy-Item -LiteralPath ('{old.REMOTE}/'+$_) -Destination '{REMOTE}'}}
            $cfg=Get-Content -LiteralPath '{old.REMOTE}/session.json' -Raw | ConvertFrom-Json; $cfg.port={PORT};
            $cfg | Add-Member -NotePropertyName files -NotePropertyValue $true;
            $cfg | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath '{REMOTE}/session.json' -Encoding Ascii
            """, peer)
            if new_python(peer) != peer[4]:
                ps(f"Copy-Item -LiteralPath '{old.REMOTE}/runtime' -Destination '{REMOTE}/runtime' -Recurse; "
                   f"if ((Get-FileHash '{peer[4]}').Hash -ne (Get-FileHash '{new_python(peer)}').Hash) {{throw 'runtime mismatch'}}", peer)
            sp.run(['scp', *old.options(peer), *(str(ROOT/n) for n in ASSETS), old.target(peer)+':'+REMOTE+'/'],
                   check=True, timeout=20)
            quoted = ','.join(f"'{REMOTE}/{n}'" for n in ASSETS)
            actual = ps(f'@({quoted}) | ForEach-Object {{ (Get-FileHash -LiteralPath $_).Hash }}', peer)
            assert actual.lower().splitlines() == [hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in ASSETS]
        import sys
        pyw = Path(sys._base_executable).with_name('pythonw.exe')
        assert pyw.is_file()
        ps(f"""$name='{TASK}'; $program='{pyw}'
        New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress 192.168.6.3,192.168.6.4 -Program $program -Profile Any | Out-Null
        $a=New-ScheduledTaskAction -Execute $program -Argument '"{ROOT/'clipboard_session.py'}" listen "{ROOT/'session.json'}"' -WorkingDirectory '{ROOT}'
        $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
        $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $name -Action $a -Principal $p -Settings $s | Out-Null
        Start-ScheduledTask -TaskName $name
        """)
        log = ROOT/'status.log'
        for _ in range(40):
            if log.exists() and 'S61_LISTENING' in log.read_text():
                break
            time.sleep(.25)
        else:
            raise RuntimeError('listener not ready')
        for peer in staged:
            command = f'{new_python(peer)} {REMOTE}/clipboard_session.py probe {REMOTE}/session.json'
            result = sp.run(['ssh', *old.options(peer), old.target(peer), command], capture_output=True, timeout=15)
            if result.returncode or b'S61_PEER_READY' not in result.stdout:
                raise RuntimeError(f'{peer[1]} file TLS probe failed (exit {result.returncode}): '
                                   + (result.stdout + result.stderr).decode('utf-8', 'replace'))
            print(peer[1], 'PINNED_V3_READY', flush=True)
        assert log.read_text().count('S61_PROBE_OK') == 2
        prior_idle()
        viewer_hashes = []
        for peer in staged:
            launched.append(peer)
            launcher, viewer = switch(peer).splitlines()
            viewer_hashes.append(viewer)
            print(peer[1], 'LAUNCHER_SHA256', launcher, 'V32_SHA256', viewer, flush=True)
        assert len(set(viewer_hashes)) == 1, 'viewer hashes differ'
        prior_idle()
        ps(f"Stop-ScheduledTask -TaskName '{old.TASK}'")
        old_stopped = True
        print(ps(f"""$t=Get-ScheduledTask -TaskName '{TASK}'; $i=Get-ScheduledTaskInfo -TaskName '{TASK}';
        $t.State; $t.Settings.ExecutionTimeLimit; $i.LastRunTime.AddHours(8).ToString('o');
        (Get-ScheduledTask -TaskName '{old.TASK}').State"""))
    except BaseException:
        for peer in reversed(launched):
            try:
                switch(peer, rollback=True)
                print(peer[1], 'ROLLBACK_VERIFIED', flush=True)
            except Exception:
                print(peer[1], 'ROLLBACK_FAILED', flush=True)
        try:
            if old_stopped:
                ps(f"Start-ScheduledTask -TaskName '{old.TASK}'")
            ps(f"""if (Get-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue) {{
                Stop-ScheduledTask -TaskName '{TASK}'; Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false
            }}; Get-NetFirewallRule -Name '{TASK}' -ErrorAction SilentlyContinue | Remove-NetFirewallRule""")
        finally:
            raise


if __name__ == '__main__':
    main()
