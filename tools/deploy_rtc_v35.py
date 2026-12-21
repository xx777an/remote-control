"""Publish v35 to both daily launchers; --rollback restores S8.1 and v34."""
import json
import re
import shutil
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import deploy_s81_daily as prior

d = prior.d
HOST = d.ROOT / 'tmp/rtc-v35-live'
CLIENT = 'C:/rtc/rtc-v35'
EXE = 'rtc_v35.exe'
SRC = d.ROOT / 'spikes/005-video/cpp/vpldec/bin-resume-title-volume'
GAIN = d.ROOT / 'tmp/rtc_audio_volume.exe'
PY = ('clipboard_session.py', 'rtc_drop.py', 'rtc_drop_session.py', 'rtc_audio.py')
DEPS = ('clipboard_text.py', 'clipboard_file_session.py', 'clipboard_filewire.py',
        'rtc_drop_reverse.py', 'clipboard_virtual.dll', 'resolve.exe')
OLD_ENTRY = f'{prior.BUNDLE}/{prior.SCRIPT} view {prior.BUNDLE}/{prior.CONFIG} -- C:/rtc/rtc_v34.exe'
NEW_ENTRY = f'{CLIENT}/clipboard_session.py view {CLIENT}/session.json -- {CLIENT}/{EXE}'
OLD_ARGS = f'"{prior.HOST/prior.SCRIPT}" listen "{prior.HOST/prior.CONFIG}"'
NEW_ARGS = f'"{HOST/"clipboard_session.py"}" listen "{HOST/"session.json"}"'


def require(test, message):
    if not test:
        raise RuntimeError(message)


def host_stage():
    HOST.mkdir(exist_ok=True)
    require(not (HOST / 'status.log').exists(), 'Use a fresh host staging directory')
    for name in PY:
        shutil.copyfile(d.TOOLS / name, HOST / name)
    for name in (*DEPS, 'input_server.py'):
        shutil.copyfile(prior.HOST / name, HOST / name)
    cfg = json.loads((prior.HOST / prior.CONFIG).read_text(encoding='utf-8'))
    for key in ('ca', 'cert', 'key'):
        path = prior.HOST / cfg[key]
        require(path.is_file(), f'Missing host {key}')
        cfg[key] = str(path)
    (HOST / 'session.json').write_text(json.dumps(cfg), encoding='ascii')
    helper = 'import clipboard_session, rtc_drop_session as t; from clipboard_file_session import validate_runtime; validate_runtime(); print(t.physical_output_rect(0))'
    import subprocess
    result = subprocess.check_output([sys.executable, '-B', '-c', helper], cwd=HOST, timeout=15)
    require(re.search(rb'\(0, 0, \d+, \d+\)', result) is not None, 'Host DXGI lookup failed: '+repr(result))
    print('xj-f HOST_BUNDLE_READY', result.decode().strip(), flush=True)


def stage(peer):
    require(d.ps('$env:COMPUTERNAME', peer).casefold() == peer[1].casefold(), 'wrong peer')
    name = f'C:/rtc/{peer[3]}'
    deps = ','.join(f"'{name}'" for name in DEPS)
    d.ps(f'''$p='{name}'
    if (Test-Path -LiteralPath ($p+'.pre-v35.bak')) {{throw 'Launcher backup already exists'}}
    if (([regex]::Matches([IO.File]::ReadAllText($p),[regex]::Escape('{OLD_ENTRY}'))).Count -ne 1) {{throw 'Unexpected daily entry'}}
    New-Item -ItemType Directory -Path '{CLIENT}' -Force | Out-Null
    foreach ($n in @({deps})) {{
        Copy-Item -LiteralPath ('{prior.BUNDLE}/'+$n) -Destination '{CLIENT}' -Force
        if ((Get-FileHash ('{CLIENT}/'+$n)).Hash -ne (Get-FileHash ('{prior.BUNDLE}/'+$n)).Hash) {{throw 'Dependency hash mismatch'}}
    }}
    $c = [IO.File]::ReadAllText('{prior.BUNDLE}/{prior.CONFIG}') | ConvertFrom-Json
    foreach ($k in @('ca','cert','key')) {{
        $c.$k = [IO.Path]::GetFullPath([IO.Path]::Combine('{prior.BUNDLE}',$c.$k))
        if (!(Test-Path -LiteralPath $c.$k -PathType Leaf)) {{throw ('Missing TLS dependency '+$k)}}
    }}
    if (!(Test-Path -LiteralPath $c.audio_player -PathType Leaf)) {{throw 'Missing player'}}
    $c | Add-Member -NotePropertyName audio_volume -NotePropertyValue '{CLIENT}/rtc_audio_volume.exe' -Force
    [IO.File]::WriteAllText('{CLIENT}/session.json',($c | ConvertTo-Json -Depth 5),(New-Object Text.UTF8Encoding($false)))''', peer)
    assets = [(d.TOOLS / n, n) for n in PY] + [(SRC/'ffdec_client.exe', EXE), (GAIN, GAIN.name)]
    assets.extend((f, f.name) for f in sorted(SRC.glob('*.dll')))
    require(len(assets) == 13, 'Expected seven FFmpeg DLLs')
    for local, name in assets:
        dest = f'{CLIENT}/{name}'
        prior.scp(local, peer, dest)
        prior.assert_hash(peer, dest, local)
    out = d.ps(f"& '{CLIENT}/rtc_audio_volume.exe'; [Console]::WriteLine($LASTEXITCODE)", peer)
    require(out.splitlines()[-1] == '2', f'{peer[1]} session volume helper failed to load: {out}')
    print(peer[1], 'BUNDLE_HASHES_OK', flush=True)


def action():
    return d.ps(f"(Get-ScheduledTask -TaskName '{d.TASK}').Actions[0].Arguments")


def change_host(enable):
    old, new = (OLD_ARGS, NEW_ARGS) if enable else (NEW_ARGS, OLD_ARGS)
    workdir = HOST if enable else prior.HOST
    d.ps(f'''$name='{d.TASK}'
    $t=Get-ScheduledTask -TaskName $name
    if ($t.Actions[0].Arguments -cne '{old}') {{throw 'Unexpected listener command'}}
    if (${str(enable).lower()} -and @(Get-NetTCPConnection -LocalPort {d.PORT} -State Established -ErrorAction SilentlyContinue).Count) {{throw 'Active remote session; leaving listener unchanged'}}
    Stop-ScheduledTask -TaskName $name
    try {{
        $a=New-ScheduledTaskAction -Execute $t.Actions[0].Execute -Argument '{new}' -WorkingDirectory '{workdir}'
        Set-ScheduledTask -TaskName $name -Action $a | Out-Null
        Start-ScheduledTask -TaskName $name
    }} catch {{
        Set-ScheduledTask -TaskName $name -Action $t.Actions | Out-Null
        Start-ScheduledTask -TaskName $name
        throw
    }}''')
    require(action() == new, 'Listener action readback mismatch')
    for _ in range(40):
        try:
            with socket.create_connection(('192.168.6.2', d.PORT), .25):
                print('xj-f LISTENER_READY', flush=True)
                return
        except OSError:
            time.sleep(.25)
    raise RuntimeError('Listener start timed out')


def probe(peer, enable=True):
    if not enable:
        prior.probe(peer, True)
        return
    out = d.ps(f"$env:RTC_SESSION_DIAGNOSTIC='1'; & {peer[4]} -B {CLIENT}/clipboard_session.py probe {CLIENT}/session.json; if ($LASTEXITCODE) {{throw 'Readiness failed'}}", peer)
    require(out.splitlines() == ['S61_PEER_READY', 'S61_AUDIO_PEER_READY'], (peer[1], out))
    print(peer[1], out.replace(chr(10), ' ').replace(chr(13), ''), flush=True)


def decode(peer):
    out = d.ps(f"$env:RTC_SESSION_DIAGNOSTIC='1'; & '{CLIENT}/{EXE}' --udp 192.168.6.2:8861 --cursor-host 192.168.6.2:8851 --display-output 0 --nopresent --seconds 7; if ($LASTEXITCODE) {{throw 'Decode smoke test failed'}}", peer)
    m = re.search(r'\bdecoded\s*=\s*([1-9]\d*)', out)
    require('decode_mode:d3d11' in out and m is not None, (peer[1], out[-2500:]))
    print(peer[1], 'D3D11_DECODED', m[1], flush=True)


def switch(peer, enable):
    name = f'C:/rtc/{peer[3]}'
    print(peer[1], d.ps(f'''$p='{name}'; $b=$p+'.pre-v35.bak'; $tmp=$p+'.v35.tmp'
    $v=[IO.File]::ReadAllText($p)
    if (${str(enable).lower()}) {{
        if (([regex]::Matches($v,[regex]::Escape('{OLD_ENTRY}'))).Count -ne 1) {{throw 'Unexpected launcher'}}
        if (Test-Path -LiteralPath $b) {{throw 'Backup exists'}}
        $oldHash=(Get-FileHash -LiteralPath $p).Hash
        $v=$v.Replace('{OLD_ENTRY}','{NEW_ENTRY}').Replace("$"+"env:RTC_REVERSE_DRAG_PINNED='1'","$"+"env:RTC_REVERSE_DRAG_PINNED='0'")
        $tokens=$null; $errors=$null
        [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
        if ($errors.Count) {{throw 'Launcher parse error'}}
        [IO.File]::WriteAllText($tmp,$v,(New-Object Text.UTF8Encoding($true)))
        [IO.File]::Replace($tmp,$p,$b)
        if ((Get-FileHash -LiteralPath $b).Hash -ne $oldHash -or [IO.File]::ReadAllText($p) -cne $v) {{throw 'Launcher readback mismatch'}}
    }} elseif ($v.Contains('{NEW_ENTRY}') -and (Test-Path -LiteralPath $b)) {{
        Copy-Item -LiteralPath $b -Destination $tmp -Force
        [IO.File]::Replace($tmp,$p,$null)
        if ((Get-FileHash -LiteralPath $p).Hash -ne (Get-FileHash -LiteralPath $b).Hash) {{throw 'Rollback readback mismatch'}}
    }}
    (Get-FileHash -LiteralPath $p).Hash''', peer), flush=True)


def rollback():
    for peer in prior.PEERS:
        switch(peer, False)
    if action() == NEW_ARGS:
        change_host(False)
    for peer in prior.PEERS:
        probe(peer, False)


def main():
    if sys.argv[1:] == ['--rollback']:
        rollback()
        return
    require(sys.argv[1:] in ([], ['--stage']), 'Use --stage or --rollback')
    require(action() == OLD_ARGS, 'Unexpected current host listener')
    host_stage()
    with ThreadPoolExecutor() as pool:
        list(pool.map(stage, prior.PEERS))
    for peer in prior.PEERS:
        decode(peer)
    if sys.argv[1:] == ['--stage']:
        return
    try:
        change_host(True)
        for peer in prior.PEERS:
            probe(peer)
        for peer in prior.PEERS:
            switch(peer, True)
        for peer in prior.PEERS:
            require(NEW_ENTRY in d.ps(f"[IO.File]::ReadAllText('C:/rtc/{peer[3]}')", peer), 'Wrong daily launcher after switch')
            prior.assert_hash(peer, f'{CLIENT}/{EXE}', SRC/'ffdec_client.exe')
            probe(peer)
    except BaseException:
        if action() == NEW_ARGS:
            rollback()
        raise


if __name__ == '__main__':
    main()
