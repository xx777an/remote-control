"""Drive the staged bundles via their real WinForms controls in the login sessions."""
import base64
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shutil
import sys
import time

from stage_pair_trial import BASE, REMOTE, PEER_NAME, ps, upload

TAG = sys.argv[1]
assert re.fullmatch(r'lan-[0-9a-f]{8}', TAG)
LOCAL = BASE / TAG / 'RemoteClientLanTrial'
PEER = (REMOTE + '/' + TAG + '/RemoteClientLanTrial').replace('/', chr(92))
SCRIPT = Path(__file__).with_name('trial_window.ps1')


def ui(remote, mode, peer_code='', *, pin='', limited=False, quiet=False, drop_only=False):
    root = PEER if remote else str(LOCAL)
    script = str(Path(root) / SCRIPT.name)
    task = 'Hermes-Rtc-' + TAG
    body = f"& '{script}' -Root '{root}' -Mode '{mode}' -PeerCode '{peer_code}' -Pin '{pin}'"
    if drop_only:
        if PEER_NAME != 'ai9h365-880m' or mode not in ('start', 'arm', 'request', 'allow', 'viewer'):
            raise ValueError('invalid scoped drop UI operation')
        body += ' -DropOnly'
    receipt = root + ('/qa-results/ui-result.txt' if drop_only else '/ui-result.txt')
    encoded = base64.b64encode(body.encode('utf-16le')).decode()
    if quiet or limited or mode in ('target-start', 'target-check', 'target-result', 'input-point', 'verify-input', 'verify-input-return', 'verify-game', 'verify-ime', 'host-input-log'):
        launcher = f"-Execute 'wscript.exe' -Argument '//B //Nologo \"{root}/trial_quiet.vbs\" {encoded}'"
    else:
        launcher = f"-Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}'"
    return ps(f"$ProgressPreference='SilentlyContinue'; $n='{task}'; $r='{receipt}'; "
              "Remove-Item -LiteralPath $r -ErrorAction SilentlyContinue; "
              "$u=(Get-CimInstance Win32_ComputerSystem).UserName; if (-not $u) {throw 'no console user'}; "
              f"$a=New-ScheduledTaskAction {launcher}; "
              "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 28); "
              f"$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel {'Limited' if limited else 'Highest'}; "
              "Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s -Force | Out-Null; "
              "try { Start-ScheduledTask -TaskName $n; $d=[DateTime]::UtcNow.AddSeconds(21); "
              "do {Start-Sleep -Milliseconds 300} until ((Test-Path -LiteralPath $r) -or [DateTime]::UtcNow -ge $d); "
              "if (-not (Test-Path -LiteralPath $r)) {$i=Get-ScheduledTaskInfo -TaskName $n; throw ('no interactive result; task='+$i.LastTaskResult)}; "
              "[Convert]::ToBase64String([IO.File]::ReadAllBytes($r)); "
              "} finally { Unregister-ScheduledTask -TaskName $n -Confirm:$false }", remote=remote)


def run(remote, mode, code='', *, pin='', limited=False, quiet=False, drop_only=False):
    raw = ui(remote, mode, code, pin=pin, limited=limited, quiet=quiet, drop_only=drop_only)
    result = base64.b64decode(raw).decode('utf-8-sig').strip()
    print((PEER_NAME if remote else 'xj-f'), mode, result, flush=True)
    if result.startswith('ERROR'):
        raise RuntimeError(result)
    return result


def shortcut(remote):
    root = PEER if remote else str(LOCAL)
    codes = ','.join(str(ord(c)) for c in '自研远程-局域网试用')
    body = f"$app=Join-Path '{root}' 'RemoteClientLanTrial.exe'; $name=-join ({codes} | ForEach-Object {{[char]$_}}); "
    body += ("$desktop=[Environment]::GetFolderPath('DesktopDirectory'); $f=Join-Path $desktop ($name+'.lnk'); "
             "$w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut($f); "
             "if (!(Test-Path -LiteralPath $app)) {throw 'missing target'}; "
             "if ((Test-Path -LiteralPath $f) -and $s.TargetPath -ne $app) {throw 'existing shortcut differs'}; "
             "$s.TargetPath=$app; $s.WorkingDirectory=Split-Path -Parent $app; $s.Save(); "
             "if (!(Test-Path -LiteralPath $f) -or $w.CreateShortcut($f).TargetPath -ne $app) {throw 'shortcut mismatch'}; 'SHORTCUT_OK'")
    print('147' if remote else 'xj-f', ps(body, remote=remote), flush=True)


if __name__ == '__main__':
    if '--shortcut' in sys.argv:
        with ThreadPoolExecutor() as pool:
            list(pool.map(shortcut, (False, True)))
        sys.exit()
    if '--close' in sys.argv:
        with ThreadPoolExecutor() as pool:
            list(pool.map(lambda remote: run(remote, 'close'), (False, True)))
        sys.exit()
    shutil.copy2(SCRIPT, LOCAL / SCRIPT.name)
    upload([SCRIPT], PEER.replace(chr(92), '/'))
    with ThreadPoolExecutor() as pool:
        a = pool.submit(run, False, 'arm')
        b = pool.submit(run, True, 'start')
        a.result()
        b.result()
    port = __import__('json').loads((LOCAL / 'device/config.json').read_text())['listen']['port']
    print(ps(f"$c=New-Object Net.Sockets.TcpClient; try {{ $t=$c.ConnectAsync('192.168.6.2',{port}); if (!$t.Wait(2000) -or !$c.Connected) {{throw 'LAN port unreachable'}}; 'LAN_PORT_OK' }} finally {{$c.Dispose()}}", remote=True), flush=True)
    run(True, 'request', (LOCAL / 'device/code.txt').read_text())
    run(False, 'allow')
    time.sleep(3)
    with ThreadPoolExecutor() as pool:
        a = pool.submit(run, False, 'status')
        b = pool.submit(run, True, 'viewer')
        a.result()
        b.result()
