"""Stage the short-lived S6.1 trial on xj-f and 147; no daily host restart."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess as sp
import sys
import time

from test_clipboard_text import Trust

HERE = Path(__file__).resolve().parent
HOST = HERE.parents[0] / 'tmp' / 's61-live'
REMOTE = 'C:/rtc/s61-trial'
TARGET = 'Administrator@192.168.6.3'
OPTS = ['-i', str(Path.home() / '.ssh/id_ed25519_147'), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4']
PORT = 8853
TASK = 'Hermes-RTC-S61-Trial'


def ps(script, remote=False):
    cmd = ['powershell.exe', '-NoProfile', '-EncodedCommand', base64.b64encode(script.encode('utf-16-le')).decode()]
    if remote:
        cmd = ['ssh', *OPTS, TARGET, *cmd]
    return sp.check_output(cmd, timeout=25).decode('utf-8', errors='replace').strip()


def acl(path, account):
    return f"$p='{path}'; New-Item -ItemType Directory -Path $p -ErrorAction Stop | Out-Null; icacls $p /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '{account}:(OI)(CI)F' | Out-Null; if ($LASTEXITCODE -ne 0) {{ throw 'ACL failed' }}"


def pack(dest, side, cfg, pin):
    paths = []
    for name, source in [('ca.pem', cfg.ca), ('peer.pem', cfg.cert), ('peer.key', cfg.key),
                         ('clipboard_session.py', HERE / 'clipboard_session.py'), ('clipboard_text.py', HERE / 'clipboard_text.py')]:
        path = dest / name
        path.write_bytes(Path(source).read_bytes())
        paths.append(path)
    path = dest / 'session.json'
    path.write_text(json.dumps(dict(address='192.168.6.2', port=PORT, ca='ca.pem', cert='peer.pem', key='peer.key',
                                    peer_pin=pin, server_name='clip.test')), encoding='ascii')
    return [*paths, path]


def start_host():
    pythonw = Path(sys._base_executable).with_name('pythonw.exe')
    assert pythonw.is_file(), pythonw
    print(ps(f"""
$ErrorActionPreference='Stop'
$program='{pythonw}'
$task='{TASK}'
New-NetFirewallRule -Name $task -DisplayName $task -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress 192.168.6.3 -Program $program -Profile Any | Out-Null
$action=New-ScheduledTaskAction -Execute $program -Argument '"{HOST / 'clipboard_session.py'}" listen "{HOST / 'session.json'}"' -WorkingDirectory '{HOST}'
$principal=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $task
"""))
    deadline = time.monotonic() + 12
    log = HOST / 'status.log'
    while time.monotonic() < deadline and not (log.exists() and 'S61_LISTENING' in log.read_text()):
        time.sleep(.25)
    assert log.exists() and 'S61_LISTENING' in log.read_text(), 'host did not start listening'
    print(ps(f"$n=Get-NetTCPConnection -LocalAddress 192.168.6.2 -LocalPort {PORT} -State Listen -ErrorAction Stop; Get-Process -Id $n.OwningProcess | Select-Object Id,SessionId,MainWindowHandle; (Get-ScheduledTaskInfo -TaskName '{TASK}').LastRunTime.ToString('o')"))


def verify_remote(files):
    expected = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.suffix != '.key']
    names = ','.join(f"'{REMOTE}/{p.name}'" for p in files if p.suffix != '.key')
    actual = ps(f"@({names}) | ForEach-Object {{ (Get-FileHash -Algorithm SHA256 -LiteralPath $_).Hash }}", True)
    assert actual.lower().splitlines() == expected, 'deployment SHA-256 mismatch'
    probe = sp.check_output(['ssh', *OPTS, TARGET, f'py -3 {REMOTE}/clipboard_session.py probe {REMOTE}/session.json'], timeout=15)
    assert b'S61_PEER_READY' in probe
    assert 'S61_PROBE_OK' in (HOST / 'status.log').read_text()
    print('147 DIRECT_PINNED_TLS_PROBE_PASS')
    video = sp.run(['ssh', *OPTS, TARGET, 'C:/rtc/rtc_v27.exe --udp 192.168.6.2:8861 --control 192.168.6.2:8860 --nopresent --seconds 6'], capture_output=True, timeout=18)
    text = (video.stdout + video.stderr).decode('utf-8', 'replace')
    print('\n'.join(l for l in text.splitlines() if any(x in l for x in ('decoded=', 'decode_mode', 'FATAL'))))
    if video.returncode or not __import__('re').search(r'decoded=[1-9][0-9]*', text):
        raise RuntimeError('daily video probe did not decode a frame')


def switch_launcher():
    print(ps(f"""
$ErrorActionPreference='Stop'
$p='C:/rtc/rtc_launch.ps1'
$backup='C:/rtc/rtc_launch.pre-s61.ps1'
if (Test-Path -LiteralPath $backup) {{ throw 'backup already exists' }}
$old=[IO.File]::ReadAllText($p)
$b=[char]92
$needle='& C:'+$b+'rtc'+$b+'rtc_v27.exe '
if ([regex]::Matches($old,[regex]::Escape($needle)).Count -ne 1) {{ throw 'unexpected viewer line' }}
$changed=$old.Replace($needle,'& py.exe -3 {REMOTE}/clipboard_session.py view {REMOTE}/session.json -- '+$needle.Substring(2))
$errors=$null; $tokens=$null
[void][System.Management.Automation.Language.Parser]::ParseInput($changed,[ref]$tokens,[ref]$errors)
if ($errors.Count -ne 0) {{ throw 'launcher parse failed' }}
$staged='C:/rtc/rtc_launch.s61-stage.ps1'
[IO.File]::WriteAllText($staged,$changed,(New-Object Text.UTF8Encoding($true)))
[IO.File]::Replace($staged,$p,$backup)
if (-not ([IO.File]::ReadAllText($p).Contains('clipboard_session.py view'))) {{ throw 'launcher readback failed' }}
Get-FileHash $p,$backup | Select-Object Hash,Path
""", True))


def main():
    if HOST.exists():
        raise RuntimeError('trial already staged; inspect before redeploying')
    ps(acl(HOST, 'xj-f' + chr(92) + 'Administrator'))
    ps(acl(REMOTE, '147kf-59' + chr(92) + 'Administrator'), True)
    try:
        Trust.setUpClass()
        cfg, pin = Trust.configs, Trust.pins
        pack(HOST, 'listen', cfg['listen'], pin['connect'])
        stage = Path(cfg['connect'].ca).parent / 'stage'
        stage.mkdir()
        files = pack(stage, 'connect', cfg['connect'], pin['listen'])
        sp.run(['scp', *OPTS, *map(str, files), f'{TARGET}:{REMOTE}/'], check=True, timeout=15)
        start_host()
        verify_remote(files)
        switch_launcher()
    finally:
        Trust.doClassCleanups()


if __name__ == '__main__':
    main()
