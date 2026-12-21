"""Push the diagnostic reverse-drag build (rtc_v34) to both daily entries."""
import base64
import hashlib
import subprocess as sp
from pathlib import Path

import deploy_s73_daily as d73

ROOT = d73.ROOT
EXE = ROOT / 'spikes/005-video/cpp/vpldec/bin-s73/ffdec_client.exe'
REMOTE_EXE = 'C:/rtc/rtc_v34.exe'
PEERS = [('192.168.6.3', '147kf-59', 'id_ed25519_147', 'rtc_launch.ps1', 'py.exe -3'),
         ('192.168.6.4', 'AI9H365-880M', 'id_ed25519_remote', 'rtc_launch_ai9.ps1',
          'C:/rtc/s63-trial/runtime/python.exe')]


def ps(script, peer):
    prefix = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
    return sp.check_output(['ssh', *d73.old.options(peer), '-o', 'StrictHostKeyChecking=yes', d73.old.target(peer),
                            'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                            base64.b64encode((prefix + script).encode('utf-16-le')).decode()],
                           timeout=60).decode('utf-8', 'replace').strip()


def launcher(peer):
    body = d73.launcher(peer[4], 'C:\\rtc\\run.log').replace('rtc_v33.exe', 'rtc_v34.exe')
    body = body.replace("$env:RTC_REVERSE_DRAG_PINNED='1'",
                        "$env:RTC_REVERSE_DRAG_PINNED='1'\n$env:RTC_REVERSE_DEBUG='1'")
    return body


def main():
    digest = hashlib.sha256(EXE.read_bytes()).hexdigest().upper()
    for peer in PEERS:
        sp.run(['scp', *d73.old.options(peer), '-o', 'StrictHostKeyChecking=yes', str(EXE),
                d73.old.target(peer) + ':' + REMOTE_EXE], check=True, timeout=120)
        actual = ps(f"(Get-FileHash -LiteralPath '{REMOTE_EXE}' -Algorithm SHA256).Hash", peer)
        assert actual == digest, (peer[1], actual)
        local = ROOT / f'tmp/v34-launch-{peer[1].split("-")[0].lower()}.ps1'
        local.write_text(launcher(peer), encoding='utf-8')
        sp.run(['scp', *d73.old.options(peer), '-o', 'StrictHostKeyChecking=yes', str(local),
                d73.old.target(peer) + ':C:/rtc/_v34.tmp'], check=True, timeout=30)
        out = ps(f"""$p='C:/rtc/{peer[3]}'; $b=$p+'.pre-v34.bak'
        $v=[IO.File]::ReadAllText('C:/rtc/_v34.tmp')
        $tokens=$null; $errors=$null
        [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
        if ($errors.Count) {{throw 'launcher parse error'}}
        Copy-Item -LiteralPath $p -Destination $b -Force
        [IO.File]::WriteAllText($p,$v,(New-Object Text.UTF8Encoding($true)))
        Remove-Item -LiteralPath 'C:/rtc/_v34.tmp'
        if ([IO.File]::ReadAllText($p) -cne $v) {{throw 'readback mismatch'}}
        if (-not ([IO.File]::ReadAllText($p) -match 'rtc_v34')) {{throw 'exe target missing'}}
        (Get-FileHash $p -Algorithm SHA256).Hash""", peer)
        print(peer[1], 'V34_READY', 'EXE', digest, 'LAUNCHER', out, flush=True)


if __name__ == '__main__':
    main()
