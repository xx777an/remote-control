"""Deploy a scoped 8-hour S6.2 trial to the two existing RTC launchers."""
from datetime import datetime, timedelta
import base64
import hashlib
import json
from pathlib import Path
import shutil
import ssl
import subprocess as sp
import sys
import time
import zipfile

from test_clipboard_text import Trust

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent / 'tmp' / 's62-live'
REMOTE = 'C:/rtc/s62-trial'
TASK = 'Hermes-RTC-S62-Trial'
PORT = 8854
PEERS = [('192.168.6.3', '147kf-59', 'id_ed25519_147', 'rtc_launch.ps1', 'py.exe -3'),
         ('192.168.6.4', 'AI9H365-880M', 'id_ed25519_remote', 'rtc_launch_ai9.ps1', REMOTE + '/runtime/python.exe')]


def options(peer):
    return ['-i', str(Path.home() / '.ssh' / peer[2]), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5']


def target(peer):
    return 'Administrator@' + peer[0]


def ps(script, peer=None):
    args = ['powershell.exe', '-NoProfile', '-EncodedCommand', base64.b64encode(script.encode('utf-16-le')).decode()]
    if peer:
        args = ['ssh', *options(peer), target(peer), *args]
    return sp.check_output(args, timeout=30).decode('utf-8', 'replace').strip()


def restricted(path, account):
    return f"""$ErrorActionPreference='Stop'; $p='{path}'
    New-Item -ItemType Directory -Path $p | Out-Null
    icacls $p /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '{account}:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) {{ throw 'ACL failed' }}"""


def stage(dest, ca, cert, key, **pin):
    for name, path in [('ca.pem', ca), ('peer.pem', cert), ('peer.key', key), *[(n, TOOLS/n) for n in ('clipboard_text.py', 'clipboard_session.py')]]:
        shutil.copyfile(path, dest / name)
    (dest / 'session.json').write_text(json.dumps(dict(address='192.168.6.2', port=PORT, ca='ca.pem', cert='peer.pem', key='peer.key', server_name='clip.test', images=True, **pin)), encoding='ascii')


def new_client(ca):
    root = Path(ca).parent
    def openssl(*args):
        sp.run(['openssl', *args], cwd=root, capture_output=True, check=True, timeout=12)
    openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=RTC AI9', '-keyout', 'ai9.key', '-out', 'ai9.csr')
    openssl('x509', '-req', '-in', 'ai9.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-days', '1', '-out', 'ai9.pem', '-extfile', 'connect.ext')
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert((root/'ai9.pem').read_text())).hexdigest()
    return root/'ai9.pem', root/'ai9.key', pin


def verify(stage_dir, peer):
    files = sorted(p.relative_to(stage_dir).as_posix() for p in stage_dir.rglob('*') if p.is_file() and p.suffix != '.key')
    names = ','.join(f"'{REMOTE}/{p}'" for p in files)
    actual = ps(f"$ErrorActionPreference='Stop'; @({names}) | ForEach-Object {{(Get-FileHash -LiteralPath $_).Hash}}", peer)
    assert actual.lower().splitlines() == [hashlib.sha256((stage_dir/p).read_bytes()).hexdigest() for p in files], 'hash mismatch'
    probe = sp.check_output(['ssh', *options(peer), target(peer), f'{peer[4]} {REMOTE}/clipboard_session.py probe {REMOTE}/session.json'], timeout=15)
    assert b'S61_PEER_READY' in probe
    print(peer[1], 'DIRECT_PINNED_TLS_PASS', flush=True)


def switch(peer):
    return ps(f"""$ErrorActionPreference='Stop'; $p='C:/rtc/{peer[3]}'; $backup=$p+'.pre-s62.bak'; $tmp=$p+'.s62-stage'
    if ((Test-Path $backup) -or (Test-Path $tmp)) {{throw 'S62 backup or stage exists'}}
    $old=[IO.File]::ReadAllText($p)
    $lead='& py.exe -3 C:/rtc/s61-trial/clipboard_session.py view C:/rtc/s61-trial/session.json -- '
    $base=$old.Replace($lead,'& ')
    $needle='& C:'+[char]92+'rtc'+[char]92+'rtc_v32.exe '
    if ([regex]::Matches($base,[regex]::Escape($needle)).Count -ne 1) {{throw 'unexpected viewer command'}}
    $wrap='& {peer[4]} {REMOTE}/clipboard_session.py view {REMOTE}/session.json -- '+$needle.Substring(2)
    $lines=$base -split ([string][char]10)
    $idx=0; while (-not $lines[$idx].StartsWith($needle)) {{ $idx++ }}
    $line=$lines[$idx].TrimEnd([char]13)
    $newLine=$line.Replace($needle,$wrap)
    $lines[$idx]='if (Test-Path -LiteralPath ''{REMOTE}/session.json'') {{ '+$newLine+' }} else {{ '+$line+' }}'
    $changed=$lines -join ([string][char]10)
    $tokens=$null; $errors=$null
    [void][System.Management.Automation.Language.Parser]::ParseInput($changed,[ref]$tokens,[ref]$errors)
    if ($errors.Count) {{throw 'launcher parse error'}}
    [IO.File]::WriteAllText($tmp,$changed,(New-Object Text.UTF8Encoding($true)))
    [IO.File]::Replace($tmp,$p,$backup)
    if ([IO.File]::ReadAllText($p) -ne $changed -or [IO.File]::ReadAllText($backup) -ne $old) {{throw 'launcher verify failed'}}
    (Get-FileHash $p).Hash
    (Get-FileHash C:/rtc/rtc_v32.exe).Hash
    """, peer)


def main():
    if ROOT.exists():
        raise RuntimeError('trial already staged')
    for peer in PEERS:
        assert ps('$env:COMPUTERNAME', peer).lower() == peer[1].lower()
        assert ps(f"(Test-Path '{REMOTE}').ToString()", peer) == 'False'
    ps(restricted(ROOT, 'xj-f'+chr(92)+'Administrator'))
    Trust.setUpClass()
    try:
        cfg, pins = Trust.configs, Trust.pins
        ai_cert, ai_key, ai_pin = new_client(cfg['connect'].ca)
        stage(ROOT, cfg['listen'].ca, cfg['listen'].cert, cfg['listen'].key, peer_pins={PEERS[0][0]: pins['connect'], PEERS[1][0]: ai_pin})
        staged = []
        for i, peer in enumerate(PEERS):
            d = Path(cfg['connect'].ca).parent / peer[1]
            d.mkdir()
            cert, key = (cfg['connect'].cert, cfg['connect'].key) if i == 0 else (ai_cert, ai_key)
            stage(d, cfg['connect'].ca, cert, key, peer_pin=pins['listen'])
            if i == 1:
                runtime = d / 'runtime'
                with zipfile.ZipFile(ROOT.parent/'python-3.14.7-embed-amd64.zip') as z:
                    z.extractall(runtime)
                publisher = ps(f"$s=Get-AuthenticodeSignature '{runtime / 'python.exe'}'; $s.Status; $s.SignerCertificate.Subject")
                assert publisher.startswith('Valid') and 'Python Software Foundation' in publisher, publisher
                with (runtime/'python314._pth').open('a', encoding='ascii') as out:
                    print('..', file=out)
                sp.run([str(runtime/'python.exe'), str(d/'clipboard_session.py'), '--help'], check=True, stdout=sp.DEVNULL)
            ps(restricted(REMOTE, peer[1]+chr(92)+'Administrator'), peer)
            sp.run(['scp', *options(peer), '-r', *map(str, d.iterdir()), target(peer)+':'+REMOTE+'/'], check=True, timeout=30)
            staged.append((d, peer))
        pyw = Path(sys._base_executable).with_name('pythonw.exe')
        assert pyw.is_file()
        print(ps(f"""$ErrorActionPreference='Stop'; $name='{TASK}'; $program='{pyw}'
        New-NetFirewallRule -Name $name -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.168.6.2 -LocalPort {PORT} -RemoteAddress 192.168.6.3,192.168.6.4 -Program $program -Profile Any | Out-Null
        $a=New-ScheduledTaskAction -Execute $program -Argument '"{ROOT/'clipboard_session.py'}" listen "{ROOT/'session.json'}"' -WorkingDirectory '{ROOT}'
        $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
        $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $name -Action $a -Principal $p -Settings $s | Out-Null
        Start-ScheduledTask -TaskName $name
        """))
        log = ROOT/'status.log'
        for _ in range(40):
            if log.exists() and 'S61_LISTENING' in log.read_text():
                break
            time.sleep(.25)
        else:
            raise RuntimeError('listener did not start')
        for d, peer in staged:
            verify(d, peer)
        assert log.read_text().count('S61_PROBE_OK') == 2
        viewer_hashes = []
        for _, peer in staged:
            launcher, viewer = switch(peer).splitlines()
            print(peer[1], 'LAUNCHER_VERIFIED', launcher, 'VIEWER_SHA256', viewer)
            viewer_hashes.append(viewer)
        assert viewer_hashes[0] == viewer_hashes[1]
        print(ps(f"$t=Get-ScheduledTask -TaskName '{TASK}'; $i=Get-ScheduledTaskInfo -TaskName '{TASK}'; $t.State; $t.Settings.ExecutionTimeLimit; $i.LastRunTime.ToString('o'); $i.LastRunTime.AddHours(8).ToString('o')"))
    finally:
        Trust.doClassCleanups()


if __name__ == '__main__':
    main()
