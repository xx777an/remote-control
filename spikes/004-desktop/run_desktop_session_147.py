"""Authorized 60 s session: xj-f real desktop -> 147 window, one fixed input action.

Scope approved by the user on 2026-11-27: LAN only (xj-f <-> 147), at most 60 s of
picture, frames only shown in the 147 window and never written to disk, exactly one
fixed input action, no system or UAC changes, stops by itself and cleans up.

Run on xj-f only:  python -u run_desktop_session_147.py --authorized-60s-session
"""
import base64
import hashlib
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time

from input_agent import InputAgent
from real_input import GuardedInput
import session_channel as sc

PS = r'''
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
if($env:COMPUTERNAME -ine '147kf-59'){exit 8}
$port=__PORT__; $name='Hermes-Desktop-View-'+[Guid]::NewGuid().ToString('N')
$d=Join-Path $env:LOCALAPPDATA $name; $e=Join-Path $d 'Viewer.exe'; $registered=$false
try {
 [void](New-Item -ItemType Directory -Path $d)
 $src=Join-Path $d 'Viewer.cs'; [IO.File]::WriteAllBytes($src,[Convert]::FromBase64String([Console]::ReadLine()))
 [IO.File]::WriteAllText((Join-Path $d 'token.txt'),[Console]::ReadLine())
 & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /r:System.Drawing.dll /r:System.Windows.Forms.dll "/out:$e" $src
 if($LASTEXITCODE -ne 0){throw 'Compile failed'}
 $window=95
 $run=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(-2); $run.EndBoundary=(Get-Date).AddMinutes(8).ToString('s')
 $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds ($window+10)) -DeleteExpiredTaskAfter (New-TimeSpan -Minutes 1)
 $action=New-ScheduledTaskAction -Execute $e -Argument ([string]$port+' desktop-stream') -WorkingDirectory $d
 $person=New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\Administrator" -LogonType Interactive
 Register-ScheduledTask -TaskName $name -Action $action -Principal $person -Trigger $run -Settings $settings | Out-Null
 $registered=$true; Start-ScheduledTask -TaskName $name
 $clock=[Diagnostics.Stopwatch]::StartNew(); $log=Join-Path $d 'viewer.log'; $seen=0; $active=$false
 while($clock.Elapsed.TotalSeconds -lt $window){
   if(Test-Path -LiteralPath $log){$rows=@(Get-Content -LiteralPath $log); for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}}
   $state=(Get-ScheduledTask -TaskName $name).State
   if($state -eq 'Running'){$active=$true} elseif($active -or $seen -gt 0){break}
   Start-Sleep -Milliseconds 100
 }
 if(Test-Path -LiteralPath $log){$rows=@(Get-Content -LiteralPath $log); for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}}
 $rc=(Get-ScheduledTaskInfo -TaskName $name).LastTaskResult; [Console]::WriteLine('RESULT '+$rc)
} finally {
 if($registered){Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $name -Confirm:$false}
 if(Test-Path -LiteralPath $d){Remove-Item -LiteralPath $d -Recurse -Force}
 if((Test-Path -LiteralPath $d) -or (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)){throw 'Cleanup failed'}
 [Console]::WriteLine('CLEAN')
}
'''

SSH = Path(os.environ['WINDIR']) / 'System32' / 'OpenSSH' / 'ssh.exe'
KEY = Path.home() / '.ssh' / 'id_ed25519_147'
TARGET = 'Administrator@192.168.6.3'
FPS = 5
SESSION_SECONDS = 60.0
INPUT_AT_FRAME = 10
FRAME_SIZE = '960x540'
PAINT = re.compile(r'^PAINT_DESKTOP (\d+) (\d+x\d+) (\d+)B sha=([0-9a-f]{12}) diff=(-?\d+) mean=(-?\d+)$')
PREFLIGHT = False


def free_ports():
    remote = 49152 + secrets.randbelow(16000)
    with socket.socket() as spare:
        spare.bind(('127.0.0.1', 0))
        local = spare.getsockname()[1]
    return local, remote


def viewer_command(local, remote):
    script = base64.b64encode(PS.replace('__PORT__', str(remote)).encode('utf-16le')).decode()
    return [str(SSH), '-4', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'ProxyCommand=none', '-o', 'ProxyJump=none',
            '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=5', '-i', str(KEY),
            '-L', f'127.0.0.1:{local}:127.0.0.1:{remote}', TARGET,
            'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', script]


def session(agent, lines, sent):
    local, remote = free_ports()
    token = secrets.token_bytes(32)
    code = Path(__file__).with_name('LanDesktopViewer.cs').read_bytes()
    with subprocess.Popen(viewer_command(local, remote), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        def collect():
            for raw in process.stdout:
                line = raw.decode('ascii', errors='replace').strip()
                if line:
                    lines.append(line)
        threading.Thread(target=collect, daemon=True).start()
        try:
            process.stdin.write(base64.b64encode(code) + b'\n' + base64.b64encode(token) + b'\n')
            process.stdin.close()
            end = time.monotonic() + 45
            while time.monotonic() < end:
                if any(line.startswith('READY session=') for line in lines):
                    break
                if process.poll() is not None:
                    raise RuntimeError(f'viewer did not start: {lines}')
                time.sleep(0.1)
            else:
                raise RuntimeError('viewer never reported READY')
            with socket.create_connection(('127.0.0.1', local), timeout=10) as sock:
                def on_frame(count, size, payload, frame_id):
                    sent[frame_id] = (len(payload), hashlib.sha256(payload).hexdigest()[:12], size)
                    if count == INPUT_AT_FRAME and not PREFLIGHT:
                        print(f'SESSION input_at_frame={count} viewer_sees={size[0]}x{size[1]}', flush=True)
                        trace = agent.run_once()
                        print(f'SESSION input_trace={trace}', flush=True)
                total = sc.stream_desktop(sock, token, deadline_seconds=6.0 if PREFLIGHT else SESSION_SECONDS,
                                          fps=FPS, on_frame=on_frame)
            print(f'SESSION frames_acked={total}', flush=True)
            process.wait(90)
        except Exception:
            if process.poll() is None:
                process.wait(20)
            time.sleep(0.5)
            raise
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(10)
    with socket.socket() as check:
        check.settimeout(2)
        assert check.connect_ex(('127.0.0.1', local)) != 0, 'forward still listening'
    print('SESSION_FORWARD_CLOSED', flush=True)


def verify(lines, sent, trace):
    paints = [(int(m.group(1)), m.group(2), int(m.group(3)), m.group(4), int(m.group(5)), int(m.group(6)))
              for m in (PAINT.match(line) for line in lines) if m]
    assert paints, f'no painted frame: {lines}'
    assert len(paints) >= 2 if PREFLIGHT else len(paints) >= 30, f'only {len(paints)} painted frames'
    ids = [p[0] for p in paints]
    assert ids == sorted(set(ids)), 'frame ids not strictly increasing'
    for frame_id, dims, length, sha, _, mean in paints:
        assert dims == FRAME_SIZE, dims
        assert frame_id in sent, f'painted frame {frame_id} was never sent'
        assert sent[frame_id][0] == length and sent[frame_id][1] == sha, \
            f'frame {frame_id} payload mismatch {sent[frame_id]} != {(length, sha)}'
    assert all(p[5] > 8 for p in paints), f'black or empty frame: {paints[:3]}'
    moving = sum(1 for p in paints if p[4] > 0)
    if not PREFLIGHT:
        assert moving >= 1, 'no frame ever changed pixels'
    first_paint = next(i for i, line in enumerate(lines) if PAINT.match(line))
    assert 'WAITING_WINDOW_PAINTED' in lines and lines.index('WAITING_WINDOW_PAINTED') < first_paint, \
        'waiting card was not painted before frames'
    for marker in ('END_MARKER', 'STREAM_WINDOW_CLOSED', 'RESULT 0', 'CLEAN'):
        assert marker in lines, f'missing {marker}: {lines}'
    assert 'REJECT_TOKEN' not in lines and not any(line.startswith('ERROR') for line in lines), lines
    if not PREFLIGHT:
        assert trace.get('entry') == GuardedInput.SAMPLE, trace
        assert trace.get('text') == GuardedInput.SAMPLE, trace
        assert trace.get('clicks_seen'), trace
    print(f'VERIFY painted={len(paints)} moving={moving} ids={ids[0]}..{ids[-1]}', flush=True)


def main():
    agent = InputAgent()
    assert agent.claim(), 'fixture window could not take the foreground'
    lines, sent, failure = [], {}, {}
    done = threading.Event()

    def worker():
        try:
            session(agent, lines, sent)
        except Exception as error:  # noqa: BLE001 - reported below
            failure['error'] = error
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True).start()
    agent.pump_until(done.is_set, 200)
    trace = agent.trace
    agent.close()
    if 'error' in failure:
        print('SESSION_LINES ' + ' | '.join(lines), flush=True)
        raise failure['error']
    verify(lines, sent, trace)
    print('XJF_DESKTOP_SESSION_PASS', flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or not __debug__:
        raise SystemExit('requires xj-f and assertions enabled')
    if sys.argv[1:] == ['--preflight-3-frames']:
        PREFLIGHT = True
    elif sys.argv[1:] != ['--authorized-60s-session']:
        raise SystemExit('requires --authorized-60s-session or --preflight-3-frames')
    main()
