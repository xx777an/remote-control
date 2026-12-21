"""Promote the pinned reverse-drag build to the daily entry on 147 and AI9.

Creates a fresh versioned bundle (host tmp/s73-live, clients C:/rtc/s73-trial),
registers port 8856 on the host, then rewrites both daily launchers with
backups and hash readback. Nothing is deleted from the previous S7.2 bundles,
so rollback = restore the .pre-s73.bak launcher and restart the S72 task.
"""
import base64
import hashlib
import json
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path

import deploy_s62_trial as old

TOOLS = old.TOOLS
ROOT = TOOLS.parent
ROOT_LIVE = ROOT / 'tmp/s73-live'
PREV_LIVE = ROOT / 'tmp/s72-live'
CLIENT = 'C:/rtc/s73-trial'
EXE_REMOTE = 'C:/rtc/rtc_v33.exe'
EXE_SRC = ROOT / 'spikes/005-video/cpp/vpldec/bin-s73/ffdec_client.exe'
PORT = 8856
TASK = 'Hermes-RTC-S73-Trial'
OLD_TASK = 'Hermes-RTC-S72-Trial'
ASSETS = ('clipboard_text.py', 'clipboard_session.py', 'clipboard_file_session.py',
          'clipboard_filewire.py', 'clipboard_virtual.dll',
          'rtc_drop.py', 'rtc_drop_session.py', 'rtc_drop_reverse.py')
CLANG = 'C:/Program Files/Windhawk/Compiler/bin/clang++.exe'
VIEW_FLAGS = ('--udp 192.168.6.2:8861 --input 192.168.6.2:8850 --control 192.168.6.2:8860 '
              '--cursor-host 192.168.6.2:8851 --cursor-shape host --cursor-mode local')


def ps(script, peer=None):
    prefix = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
    args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
            base64.b64encode((prefix + script).encode('utf-16-le')).decode()]
    if peer:
        args = ['ssh', *old.options(peer), '-o', 'StrictHostKeyChecking=yes', old.target(peer), *args]
    return sp.check_output(args, timeout=45).decode('utf-8', 'replace').strip()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest().upper()


def build_resolve(dest):
    sp.run([CLANG, '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld', '-municode',
            '-static', str(TOOLS / 'rtc_drop_shell.cpp'), '-lole32', '-loleaut32', '-loleacc',
            '-lshell32', '-luuid', '-ldwmapi', '-o', str(dest / 'resolve.exe')],
           check=True, timeout=60)


def launcher(python, log):
    return '\n'.join([
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)",
        "Add-Type -AssemblyName System.Windows.Forms",
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds",
        "$w = [Math]::Min(1600, $b.Width - 80)",
        "$h = [int]($w * 9 / 16)",
        "if ($h -gt ($b.Height - 100)) { $h = $b.Height - 100; $w = [int]($h * 16 / 9) }",
        "$x = [int](($b.Width - $w) / 2)",
        "$y = [int](($b.Height - $h) / 2)",
        'Write-Host "screen $($b.Width)x$($b.Height) -> window $w x $h at $x,$y"',
        "Set-Location C:\\rtc",
        "$env:RTC_REVERSE_DRAG_PINNED='1'",
        f"& {python} {CLIENT}/clipboard_session.py view {CLIENT}/session.json -- {EXE_REMOTE} "
        f"{VIEW_FLAGS} --x $x --y $y --w $w --h $h --tearing --seconds 3600 "
        f"2>&1 | Tee-Object -FilePath {log}",
        "",
    ])


def host_stage():
    if ROOT_LIVE.exists():
        raise FileExistsError('host bundle already staged')
    ROOT_LIVE.mkdir()
    for name in (*ASSETS, 'input_server.py'):
        shutil.copyfile(TOOLS / name, ROOT_LIVE / name)
    for name in ('ca.pem', 'peer.pem', 'peer.key'):
        shutil.copyfile(PREV_LIVE / name, ROOT_LIVE / name)
    build_resolve(ROOT_LIVE)
    cfg = json.loads((PREV_LIVE / 'session.json').read_text(encoding='ascii'))
    cfg.update(port=PORT, files=True, drop=True, drop_shell='resolve.exe', drop_pinned=True)
    (ROOT_LIVE / 'session.json').write_text(json.dumps(cfg), encoding='ascii')
    sp.run([sys._base_executable, '-E', '-B', '-c',
            'import clipboard_session, rtc_drop_reverse as r, rtc_drop_session as s; '
            'print(r.PINNED_MODE, s.physical_output_rect(0))'],
           cwd=ROOT_LIVE, check=True, timeout=20)


def client_stage(peer):
    assert ps('$env:COMPUTERNAME', peer).lower() == peer[1].lower(), peer
    py = peer[4]
    cfg = json.loads(ps(f"[IO.File]::ReadAllText('{CLIENT.replace('s73', 's72')}/session.json')", peer))
    cfg.update(port=PORT, files=True, drop=True, drop_shell='resolve.exe')
    local = ROOT / f'tmp/s73-client-{peer[1].split("-")[0].lower()}.json'
    local.write_text(json.dumps(cfg), encoding='ascii')
    if ps(f"(Test-Path -LiteralPath '{CLIENT}').ToString()", peer) != 'False':
        raise FileExistsError(f'{peer[1]} client bundle already exists')
    ps(old.restricted(CLIENT, peer[1] + chr(92) + 'Administrator'), peer)
    prev = CLIENT.replace('s73', 's72')
    ps(f"'ca.pem','peer.pem','peer.key' | ForEach-Object {{ Copy-Item -LiteralPath ('{prev}/'+$_) -Destination '{CLIENT}' }}", peer)
    files = [TOOLS / n for n in ASSETS] + [ROOT_LIVE / 'resolve.exe', local]
    sp.run(['scp', *old.options(peer), '-o', 'StrictHostKeyChecking=yes', *map(str, files), old.target(peer) + ':' + CLIENT + '/'],
           check=True, timeout=60)
    ps(f"Move-Item -LiteralPath '{CLIENT}/{local.name}' -Destination '{CLIENT}/session.json' -Force", peer)
    quoted = ','.join(f"'{CLIENT}/{n}'" for n in (*ASSETS, 'resolve.exe', 'session.json'))
    actual = ps(f"@({quoted}) | ForEach-Object {{ (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash }}", peer).splitlines()
    expect = [digest(TOOLS / n) for n in ASSETS] + [digest(ROOT_LIVE / 'resolve.exe'), digest(local)]
    if actual != expect:
        raise RuntimeError(f'{peer[1]} bundle hash mismatch')
    sp.run(['scp', *old.options(peer), '-o', 'StrictHostKeyChecking=yes', str(EXE_SRC), old.target(peer) + ':' + EXE_REMOTE],
           check=True, timeout=120)
    if ps(f"(Get-FileHash -LiteralPath '{EXE_REMOTE}' -Algorithm SHA256).Hash", peer) != digest(EXE_SRC):
        raise RuntimeError(f'{peer[1]} viewer hash mismatch')


def host_task_start():
    pyw = Path(sys._base_executable).with_name('pythonw.exe')
    ps(f"""$t=Get-ScheduledTask -TaskName '{OLD_TASK}' -ErrorAction SilentlyContinue
    if ($t) {{ Stop-ScheduledTask -TaskName '{OLD_TASK}'; Unregister-ScheduledTask -TaskName '{OLD_TASK}' -Confirm:$false }}
    $n='{TASK}'
    if (-not (Get-NetFirewallRule -Name $n -ErrorAction SilentlyContinue)) {{
      New-NetFirewallRule -Name $n -DisplayName $n -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress 192.168.6.3,192.168.6.4 -Program '{pyw}' -Profile Any | Out-Null
    }}
    $a=New-ScheduledTaskAction -Execute '{pyw}' -Argument '"{ROOT_LIVE/'clipboard_session.py'}" listen "{ROOT_LIVE/'session.json'}"' -WorkingDirectory '{ROOT_LIVE}'
    $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
    $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s | Out-Null
    Start-ScheduledTask -TaskName $n""")
    log = ROOT_LIVE / 'status.log'
    for _ in range(60):
        if log.exists() and 'S61_LISTENING' in log.read_text():
            return
        time.sleep(.25)
    raise RuntimeError('host listener not ready')


def probe(peer):
    out = ps(f"& {peer[4]} {CLIENT}/clipboard_session.py probe {CLIENT}/session.json; if ($LASTEXITCODE) {{throw 'probe failed'}}", peer)
    if out.strip() != 'S61_PEER_READY':
        raise RuntimeError(f'{peer[1]} probe: {out!r}')


def switch(peer):
    name = peer[3]
    body = launcher(peer[4], 'C:\\rtc\\run.log')
    local = ROOT / f'tmp/s73-launch-{peer[1].split("-")[0].lower()}.ps1'
    local.write_text(body, encoding='utf-8')
    sp.run(['scp', *old.options(peer), '-o', 'StrictHostKeyChecking=yes', str(local), old.target(peer) + ':C:/rtc/_s73-launch.tmp'],
           check=True, timeout=30)
    result = ps(f"""$p='C:/rtc/{name}'; $b=$p+'.pre-s73.bak'
    $v=[IO.File]::ReadAllText('C:/rtc/_s73-launch.tmp')
    $tokens=$null; $errors=$null
    [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
    if ($errors.Count) {{throw 'launcher parse error'}}
    Copy-Item -LiteralPath $p -Destination $b -Force
    [IO.File]::WriteAllText($p,$v,(New-Object Text.UTF8Encoding($true)))
    Remove-Item -LiteralPath 'C:/rtc/_s73-launch.tmp'
    if ([IO.File]::ReadAllText($p) -cne $v) {{throw 'readback mismatch'}}
    if (-not ([IO.File]::ReadAllText($p) -match 's73-trial')) {{throw 'launcher target missing'}}
    (Get-FileHash $p -Algorithm SHA256).Hash""", peer)
    return result


def main():
    assert EXE_SRC.is_file(), EXE_SRC
    peers = [('192.168.6.3', '147kf-59', 'id_ed25519_147', 'rtc_launch.ps1', 'py.exe -3'),
             ('192.168.6.4', 'AI9H365-880M', 'id_ed25519_remote', 'rtc_launch_ai9.ps1',
              'C:/rtc/s63-trial/runtime/python.exe')]
    host_stage()
    print('HOST_BUNDLE_OK', flush=True)
    for peer in peers:
        client_stage(peer)
        print(peer[1], 'CLIENT_BUNDLE_OK', flush=True)
    host_task_start()
    print('HOST_LISTENING', (ROOT_LIVE / 'status.log').read_text().count('S61_LISTENING'), flush=True)
    for peer in peers:
        probe(peer)
        print(peer[1], 'TLS_PROBE_OK', flush=True)
    if (ROOT_LIVE / 'status.log').read_text().count('S61_PROBE_OK') != len(peers):
        raise RuntimeError('host did not record both probes')
    for peer in peers:
        print(peer[1], 'LAUNCHER_SHA256', switch(peer), flush=True)
    print('VIEWER_SHA256', digest(EXE_SRC), flush=True)


if __name__ == '__main__':
    main()
