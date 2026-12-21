"""Install a four-hour, versioned LAN trial without stopping the S6.3 listener."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import shutil
import subprocess as sp
import sys

import time

import deploy_s63_trial as prev

base = prev.old
LOCAL = prev.ROOT.with_name('s72-live')
REMOTE = 'C:/rtc/s72-trial'
EXE = 'C:/rtc/rtc_s72.exe'
TASK = 'Hermes-RTC-S72-Trial'
PORT = 8856
NAMES = (*prev.ASSETS, 'rtc_drop.py', 'rtc_drop_session.py', 'rtc_drop_reverse.py', 'check_s72_bundle.py')
BUNDLE_HELPERS = ('resolve.exe',)
HOST_ONLY = ('input_server.py',)
VIEWBIN = base.TOOLS.parent / 'spikes/005-video/cpp/vpldec/bin'
PEERS = base.PEERS


def ps(script, peer=None):
    return prev.ps(script, peer)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def copy_peer(peer, sources, dest):
    sp.run(['scp', *base.options(peer), '-o', 'StrictHostKeyChecking=yes',
            *map(str, sources), base.target(peer)+':'+dest], check=True, timeout=35)


def check_bundle(folder):
    # The actual drop path lazy-loads DXGI code. A handshake alone never does.
    sp.run([sys._base_executable, '-E', '-B', '-c',
            'import rtc_drop_session as s; import rtc_drop_reverse; s.physical_output_rect(0)'],
           cwd=folder, check=True, timeout=8)


def cleanup_host():
    ps(f"""$t=Get-ScheduledTask | Where-Object TaskName -EQ '{TASK}'
    if ($t) {{ Stop-ScheduledTask -TaskName '{TASK}'; Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false }}
    if ($rule = Get-NetFirewallRule -Name '{TASK}' -ErrorAction SilentlyContinue) {{ $rule | Remove-NetFirewallRule }}
    exit 0""")


def rollback(peer):
    ps(f"""$p='C:/rtc/{peer[3]}'; $b=$p+'.pre-s72.bak'
    if ((Test-Path $b) -and [IO.File]::ReadAllText($p).Contains('{REMOTE}/session.json')) {{
        $t=$p+'.s72-restore'; [IO.File]::Copy($b,$t,$false); [IO.File]::Replace($t,$p,$null)
        if ((Get-FileHash $p).Hash -ne (Get-FileHash $b).Hash) {{throw 'rollback mismatch'}}
    }}""", peer)


def switch(peer, expiry):
    out = ps(rf"""$p='C:/rtc/{peer[3]}'; $b=$p+'.pre-s72.bak'; $t=$p+'.s72-stage'
    if ((Test-Path $b) -or (Test-Path $t)) {{ throw 'backup or stage already exists' }}
    $old=[IO.File]::ReadAllText($p); $lines=$old -split [char]10
    $ix=@(0..($lines.Count-1) | Where-Object {{ $lines[$_].Contains('{prev.REMOTE}/clipboard_session.py view') }})
    if ($ix.Count -ne 1) {{throw 'expected exactly one viewer command'}}
    $i=$ix[0]; $line=$lines[$i].TrimEnd([char]13)
    $pattern=' -- (\S+rtc_v32\.exe) '
    if ([regex]::Matches($line,$pattern).Count -ne 1) {{throw 'viewer mismatch'}}
    $branch=$line.Split('}}')[0].Trim(); $brace=$branch.IndexOf('{{')
    if ($brace -lt 0) {{throw 'missing branch'}}
    $branch=$branch.Substring($brace+1).Trim().Replace('{prev.REMOTE}/clipboard_session.py','{REMOTE}/clipboard_session.py').Replace('{prev.REMOTE}/session.json','{REMOTE}/session.json').Replace('run_v32.log','run_s72.log')
    $branch=[regex]::Replace($branch,$pattern,' -- {EXE} ')
    if (-not $branch.Contains(' -- {EXE} ')) {{throw 'viewer not updated'}}
    $new="if (([DateTimeOffset]::UtcNow -lt [DateTimeOffset]::Parse('{expiry}')) -and (Test-Path -LiteralPath '{REMOTE}/session.json')) {{ "+$branch+" }} else {{ "+$line+" }}"
    $lines[$i]=$new+[char]13; $v=$lines -join [char]10
    $tokens=$null; $errors=$null
    [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
    if ($errors.Count) {{throw ($errors | Out-String)}}
    [IO.File]::WriteAllText($t,$v,(New-Object Text.UTF8Encoding($true)))
    [IO.File]::Replace($t,$p,$b)
    if ([IO.File]::ReadAllText($p) -cne $v -or [IO.File]::ReadAllText($b) -cne $old) {{throw 'readback mismatch'}}
    (Get-FileHash -LiteralPath $p).Hash; (Get-FileHash -LiteralPath $b).Hash
    """, peer)
    print(peer[1], 'S72_LAUNCHER_AND_BACKUP', *out.splitlines(), flush=True)


def deploy():
    expiry = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(timespec='seconds')
    assert not LOCAL.exists()
    for peer in PEERS:
        assert ps('$env:COMPUTERNAME', peer).lower() == peer[1].lower()
        assert ps(f"((Test-Path '{EXE}') -or (Test-Path '{REMOTE}') -or (Test-Path 'C:/rtc/{peer[3]}.pre-s72.bak')).ToString()", peer) == 'False'
    assert not ps(f"Get-ScheduledTask | Where-Object TaskName -EQ '{TASK}' | Select-Object -ExpandProperty TaskName")
    ps(base.restricted(LOCAL.as_posix(), 'xj-f'+chr(92)+'Administrator'))
    staged = []
    switched = []
    started = False
    try:
        for name in (*NAMES, *HOST_ONLY):
            shutil.copyfile(base.TOOLS/name, LOCAL/name)
        for name in ('ca.pem', 'peer.pem', 'peer.key'):
            shutil.copyfile(prev.ROOT/name, LOCAL/name)
        cfg = json.loads((prev.ROOT/'session.json').read_text())
        cfg.update(port=PORT, drop_shell='resolve.exe')
        (LOCAL/'session.json').write_text(json.dumps(cfg), encoding='ascii')
        clang = 'C:/Program Files/Windhawk/Compiler/bin/clang++.exe'
        sp.run([clang, '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld', '-municode', '-static',
                str(base.TOOLS/'rtc_drop_shell.cpp'), '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid',
                '-ldwmapi', '-o', str(LOCAL/'resolve.exe')], check=True, timeout=30)
        assert sp.run([str(LOCAL/'resolve.exe'), 'bad', '0'], timeout=5).returncode == 2
        check_bundle(LOCAL)
        dlls = sorted(p for p in VIEWBIN.glob('*.dll') if p.name.startswith(('avcodec-', 'avutil-', 'swresample-')))
        assert dlls
        for peer in PEERS:
            ps(base.restricted(REMOTE, peer[1]+chr(92)+'Administrator'), peer)
            staged.append(peer)
            ps(f"""'ca.pem','peer.pem','peer.key' | ForEach-Object {{Copy-Item -LiteralPath ('{prev.REMOTE}/'+$_) -Destination '{REMOTE}'}}
            $cfg=Get-Content -LiteralPath '{prev.REMOTE}/session.json' -Raw | ConvertFrom-Json
            $cfg.port={PORT}; $cfg | Add-Member -Force -NotePropertyName drop -NotePropertyValue $true
            $cfg | Add-Member -Force -NotePropertyName drop_shell -NotePropertyValue 'resolve.exe'
            $cfg | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath '{REMOTE}/session.json' -Encoding Ascii""", peer)
            copy_peer(peer, (LOCAL/n for n in (*NAMES, *BUNDLE_HELPERS)), REMOTE+'/')
            copy_peer(peer, [VIEWBIN/'ffdec_client.exe'], EXE)
            pairs = [(f'{REMOTE}/{n}', LOCAL/n) for n in (*NAMES, *BUNDLE_HELPERS)]+[(EXE, VIEWBIN/'ffdec_client.exe')]
            pairs += [(f'C:/rtc/{p.name}', p) for p in dlls]
            names = ','.join(f"'{target}'" for target, _ in pairs)
            actual = ps(f"@({names}) | ForEach-Object {{ (Get-FileHash -LiteralPath $_).Hash }}", peer)
            assert actual.splitlines() == [digest(p) for _, p in pairs], (peer[1], 'asset hash mismatch')
            out = ps(f"& {prev.new_python(peer)} -E -B {REMOTE}/check_s72_bundle.py {REMOTE}/session.json; if ($LASTEXITCODE) {{throw 'controller bundle failed'}}", peer)
            if out != 'S72_CONTROLLER_BUNDLE_PASS':
                raise RuntimeError((peer[1], 'missing controller bundle result', out))
            print(peer[1], 'S72_ASSETS_VERIFIED', flush=True)
        pyw = sys._base_executable.replace('python.exe', 'pythonw.exe')
        started = True
        ps(f"""$name='{TASK}'; $program='{pyw}'
        New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress 192.168.6.3,192.168.6.4 -Program $program -Profile Any | Out-Null
        $a=New-ScheduledTaskAction -Execute $program -Argument '"{LOCAL/'clipboard_session.py'}" listen "{LOCAL/'session.json'}"' -WorkingDirectory '{LOCAL}'
        $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
        $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $name -Action $a -Principal $p -Settings $s | Out-Null
        Start-ScheduledTask -TaskName $name""")
        log = LOCAL/'status.log'
        for _ in range(40):
            if log.exists() and 'S61_LISTENING' in log.read_text():
                break
            time.sleep(.25)
        else:
            raise RuntimeError('S72 listener not ready')
        for peer in PEERS:
            out = ps(f"& {prev.new_python(peer)} {REMOTE}/clipboard_session.py probe {REMOTE}/session.json; if ($LASTEXITCODE) {{throw 'probe failed'}}", peer)
            assert out == 'S61_PEER_READY', out
            print(peer[1], 'S72_DIRECT_PINNED_TLS', flush=True)
        assert log.read_text().count('S61_PROBE_OK') == len(PEERS)
        for peer in PEERS:
            switched.append(peer)
            switch(peer, expiry)
        print(ps(f"(Get-ScheduledTask -TaskName '{TASK}').State; (Get-ScheduledTask -TaskName '{prev.TASK}').State"), flush=True)
        print('NEW_LAUNCH_DEADLINE_UTC', expiry, flush=True)
    except BaseException:
        for peer in reversed(switched):
            try:
                rollback(peer)
            except Exception:
                print(peer[1], 'ROLLBACK_FAILED', flush=True)
        if started:
            cleanup_host()
        for peer in reversed(staged):
            ps(f"Remove-Item -LiteralPath '{REMOTE}' -Recurse -Force; if (Test-Path '{EXE}') {{Remove-Item -LiteralPath '{EXE}' -Force}}", peer)
        shutil.rmtree(LOCAL)
        raise


if __name__ == '__main__':
    if sys.argv[1:] == ['--rollback']:
        for peer in PEERS:
            rollback(peer)
        cleanup_host()
    elif not sys.argv[1:]:
        deploy()
    else:
        raise SystemExit('usage: deploy_s72_trial.py [--rollback]')
