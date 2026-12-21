"""Verify the extracted combined candidate on xj-f's console without sending input."""
import asyncio
import base64
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / 'out/RemoteClientLanTrial-two-way-audio-drop.zip'


def verify(root):
    from probe_tls_engine import verify as video_check
    stage = root / 'RemoteClientLanTrial'
    # No capture of sound, clipboard access, file drop, or keystrokes in this probe.
    os.environ.pop('RTC_LAN_AUDIO_CONTROLS', None)
    os.environ.pop('RTC_LAN_DROP_MAILBOX', None)
    for direct in (False, True):
        asyncio.run(video_check(managed=True, extracted=stage, direct=direct))


def check_target(root):
    """Prove the standalone target stays foreground before attempting any input."""
    target_log = root / 'target.log'
    stop = root / 'input-finish.flag'
    quiet = HERE / 'trial_quiet.vbs'
    target = HERE / 'trial_input_target.ps1'
    body = f"& '{target.as_posix()}' -Root '{root.as_posix()}' *> '{target_log.as_posix()}'"
    encoded = base64.b64encode(body.encode('utf-16le')).decode('ascii')
    proc = subprocess.Popen(['wscript.exe', '//B', '//Nologo', str(quiet), encoded], cwd=root)
    states = []
    try:
        until = time.monotonic() + 7
        while time.monotonic() < until and proc.poll() is None:
            try:
                state = (root / 'input-ready.txt').read_text().strip()
            except OSError:
                state = ''
            if state:
                states.append(state)
            time.sleep(.2)
    finally:
        stop.touch()
        try:
            proc.wait(timeout=4)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    transitions = root / 'input-target-focus.txt'
    if transitions.exists():
        print('TARGET_FOCUS_TRANSITIONS', ' | '.join(transitions.read_text().splitlines()), flush=True)
    print('TARGET_PRESENT_SAMPLES', len(states), 'FOREGROUND', states.count('True'), flush=True)
    assert len(states) >= 10 and all(x == 'True' for x in states[-10:]), 'target did not hold foreground'


def check_audio_controls(root):
    sys.path.insert(0, str(HERE.parents[1] / 'tools'))
    from check_s82_controls import run
    stage = root / 'RemoteClientLanTrial'
    features = stage / 'features'
    asyncio.run(run(root, stage / 'viewer/ffdec_client.exe', ffmpeg=features / 'ffmpeg.exe',
                    player_exe=features / 'ffplay.exe', gain=features / 'rtc_audio_volume.exe', silent=True))


def check_drop_shell(root):
    bundle = root / 'RemoteClientLanTrial'
    features = bundle / 'features'
    sys.path[:0] = [str(features), str(HERE.parents[1] / 'tools')]
    from check_rtc_drop_lan import build_event
    from check_rtc_drop_shell import main as check
    from probe_unified_drop import check as check_session
    build_event(bundle / 'viewer')
    check(resolver=features / 'resolve.exe', session_check=lambda *args: check_session(bundle, *args))


def main(target=False, audio=False, drop=False):
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='rtc-unified-', dir=scratch) as tmp:
        root = Path(tmp)
        if not target:
            with zipfile.ZipFile(ARCHIVE) as z:
                z.extractall(root)
        task = 'Hermes-Rtc-Candidate-' + secrets.token_hex(4)
        quiet = (HERE / 'trial_quiet.vbs').as_posix()
        logfile = (root / 'verify.log').as_posix()
        marker = (root / 'exit.txt').as_posix()
        exe = Path(sys.executable).as_posix()
        openssl = shutil.which('openssl')
        if not openssl and not (target or audio):
            raise RuntimeError('OpenSSL for temporary fixture certificates is unavailable')
        openssl_dir = Path(openssl).parent.as_posix() if openssl else ''
        mode = '--run-target' if target else '--run-audio' if audio else '--run-drop' if drop else '--run'
        body = (f"$env:Path='{openssl_dir};'+$env:Path; $env:TMPDIR='{root.as_posix()}'; "
                f"& '{exe}' -B '{Path(__file__).as_posix()}' {mode} '{root.as_posix()}' *> '{logfile}'; "
                f"Set-Content -LiteralPath '{marker}' $LASTEXITCODE")
        action = base64.b64encode(body.encode('utf-16le')).decode('ascii')
        script = ("$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
                  f"$n='{task}'; $u=(Get-CimInstance Win32_ComputerSystem).UserName; if(!$u){{throw 'no logged-in console'}}; "
                  "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Highest; "
                  "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 120); "
                  f"$a=New-ScheduledTaskAction -Execute wscript.exe -Argument '//B //Nologo \"{quiet}\" {action}'; "
                  "Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s | Out-Null; "
                  "try {Start-ScheduledTask -TaskName $n; $d=[DateTime]::UtcNow.AddSeconds(115); "
                  f"do {{Start-Sleep -Milliseconds 250}} until ((Test-Path -LiteralPath '{marker}') -or [DateTime]::UtcNow -gt $d) "
                  "} finally {Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $n -Confirm:$false}; "
                  "if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {throw 'probe task survived'}")
        cmd = ['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
               base64.b64encode(script.encode('utf-16le')).decode('ascii')]
        subprocess.run(cmd, check=True, timeout=142)
        if Path(logfile).exists():
            raw = Path(logfile).read_bytes()
            print(raw.decode('utf-16' if raw.startswith(bytes([255, 254])) else 'utf-8-sig', errors='replace'))
        return int(Path(marker).read_text().strip()) if Path(marker).exists() else 124


if __name__ == '__main__':
    if sys.argv[1:2] == ['--run']:
        verify(Path(sys.argv[2]))
    elif sys.argv[1:2] == ['--run-target']:
        check_target(Path(sys.argv[2]))
    elif sys.argv[1:2] == ['--run-audio']:
        check_audio_controls(Path(sys.argv[2]))
    elif sys.argv[1:2] == ['--run-drop']:
        check_drop_shell(Path(sys.argv[2]))
    else:
        raise SystemExit(main(target='--target' in sys.argv[1:], audio='--audio' in sys.argv[1:],
                              drop='--drop' in sys.argv[1:]))
