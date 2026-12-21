"""Authorized control session: xj-f desktop -> 147 window, 147 keys/mouse -> xj-f.

The user authorized full control of xj-f on 2026-11-27, so unlike the earlier fixture
sessions every pointer and keyboard event the 147 window receives is injected into the
real desktop with SendInput. Guard rails: LAN only, 60 s of picture, the viewer self
limits to 70 s, input is only accepted while the session is armed, and the whole thing
stops and cleans up on exit.

Run on xj-f:  python -u run_desktop_control_147.py --authorized-control-session
Preflight:    python -u run_desktop_control_147.py --preflight-control
"""
import base64
import ctypes
import ctypes.wintypes as wintypes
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
import remote_input
import session_channel as sc

PS = r'''
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
if($env:COMPUTERNAME -ine '147kf-59'){exit 8}
$port=__PORT__; $name='Hermes-Desktop-Ctl-'+[Guid]::NewGuid().ToString('N')
$d=Join-Path $env:LOCALAPPDATA $name; $e=Join-Path $d 'Viewer.exe'; $registered=$false
try {
 [void](New-Item -ItemType Directory -Path $d)
 $src=Join-Path $d 'Viewer.cs'; [IO.File]::WriteAllBytes($src,[Convert]::FromBase64String([Console]::ReadLine()))
 [IO.File]::WriteAllText((Join-Path $d 'token.txt'),[Console]::ReadLine())
 $script=[Console]::ReadLine()
 if($script){[IO.File]::WriteAllText((Join-Path $d 'script.txt'),[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($script)))}
 & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /r:System.Drawing.dll /r:System.Windows.Forms.dll "/out:$e" $src
 if($LASTEXITCODE -ne 0){throw 'Compile failed'}
 $window=__LIMIT__+25
 $run=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(-2); $run.EndBoundary=(Get-Date).AddMinutes(8).ToString('s')
 $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds ($window+10)) -DeleteExpiredTaskAfter (New-TimeSpan -Minutes 1)
 $action=New-ScheduledTaskAction -Execute $e -Argument ([string]$port+' desktop-control '+[string]__LIMIT__) -WorkingDirectory $d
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
INTERACTIVE_SECONDS = 180.0
FRAME_SIZE = (960, 540)
CLICK_FRAME = (94, 95)          # half of the fixture window's screen point (188, 190)
TYPED = '远控键盘测试ABC'
SCRIPT = '\n'.join(['move %d %d' % CLICK_FRAME, 'sleep 200', 'click', 'sleep 250',
                    'type ' + TYPED, 'sleep 300'])
SCRIPT_TEXT = SCRIPT          # None = interactive session, no scripted events
PAINT = re.compile(r'^PAINT_DESKTOP (\d+) (\d+x\d+) (\d+)B sha=([0-9a-f]{12}) diff=(-?\d+) mean=(-?\d+)$')
DONE = re.compile(r'^DONE frames=(\d+) moves=(\d+) clicks=(\d+) keys=(\d+)$')
PREFLIGHT = False

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.WindowFromPoint.argtypes = (wintypes.POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetAncestor.argtypes = (wintypes.HWND, ctypes.c_uint)
user32.GetAncestor.restype = wintypes.HWND


class RECT(ctypes.Structure):
    _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                ('right', wintypes.LONG), ('bottom', wintypes.LONG)]


user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(RECT))


def window_rect(handle):
    rect = RECT()
    user32.GetWindowRect(handle, ctypes.byref(rect))
    return (rect.left, rect.top, rect.right, rect.bottom)


def free_ports():
    remote = 49152 + secrets.randbelow(16000)
    with socket.socket() as spare:
        spare.bind(('127.0.0.1', 0))
        local = spare.getsockname()[1]
    return local, remote


def viewer_command(local, remote, limit):
    render = PS.replace('__PORT__', str(remote)).replace('__LIMIT__', str(limit))
    script = base64.b64encode(render.encode('utf-16le')).decode()
    return [str(SSH), '-4', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'ProxyCommand=none', '-o', 'ProxyJump=none',
            '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=5', '-i', str(KEY),
            '-L', f'127.0.0.1:{local}:127.0.0.1:{remote}', TARGET,
            'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', script]


def cursor_window():
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    handle = user32.WindowFromPoint(wintypes.POINT(point.x, point.y))
    root = user32.GetAncestor(handle, 2)          # GA_ROOT
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(root, buffer, 256)
    return (point.x, point.y), buffer.value


def session(agent, lines, sent, report):
    local, remote = free_ports()
    token = secrets.token_bytes(32)
    code = Path(__file__).with_name('LanDesktopViewer.cs').read_bytes()
    injector = remote_input.RemoteInput(FRAME_SIZE)
    limit = 190 if SCRIPT_TEXT is None else 70
    with subprocess.Popen(viewer_command(local, remote, limit), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        def collect():
            for raw in process.stdout:
                line = raw.decode('ascii', errors='replace').strip()
                if line:
                    lines.append(line)
        threading.Thread(target=collect, daemon=True).start()
        try:
            process.stdin.write(base64.b64encode(code) + b'\n' + base64.b64encode(token) + b'\n'
                                + base64.b64encode(SCRIPT.encode('utf-8')) + b'\n')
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
                def on_input(message):
                    injector.handle(message)
                injector.arm()
                try:
                    total = sc.stream_desktop(
                        sock, token,
                        deadline_seconds=8.0 if PREFLIGHT else (INTERACTIVE_SECONDS if SCRIPT_TEXT is None else SESSION_SECONDS),
                        fps=FPS, on_frame=on_frame, on_input=on_input)
                finally:
                    injector.disarm()
                    report['counts'] = dict(injector.counts)
                    report['point'] = injector.last_point
                    report['typeahead'] = ''.join(injector.typeahead)
            print(f'SESSION frames_acked={total} input={report["counts"]}', flush=True)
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


def verify(lines, sent, report, cursor, state, agent_title):
    paints = [(int(m.group(1)), m.group(2), int(m.group(3)), m.group(4), int(m.group(5)), int(m.group(6)))
              for m in (PAINT.match(line) for line in lines) if m]
    assert paints, f'no painted frame: {lines}'
    assert len(paints) >= (2 if PREFLIGHT else 30), f'only {len(paints)} painted frames'
    ids = [p[0] for p in paints]
    assert ids == sorted(set(ids)), 'frame ids not strictly increasing'
    for frame_id, dims, length, sha, _, mean in paints:
        assert dims == '960x540', dims
        assert frame_id in sent and sent[frame_id][0] == length and sent[frame_id][1] == sha, \
            f'frame {frame_id} payload mismatch'
        assert mean > 8, f'black frame {frame_id}'
    done = [DONE.match(line) for line in lines if DONE.match(line)]
    assert done, f'missing DONE totals: {lines}'
    moves, clicks, keys = (int(done[0].group(2)), int(done[0].group(3)), int(done[0].group(4)))
    markers = ('SCRIPT_START', 'SCRIPT_DONE') if SCRIPT_TEXT else ()
    for marker in markers + ('END_MARKER', 'STREAM_WINDOW_CLOSED', 'RESULT 0', 'CLEAN'):
        assert any(line == marker or line.startswith(marker + ' ') for line in lines), f'missing {marker}: {lines}'
    assert not any(line.startswith('ERROR') for line in lines), lines
    counts = report['counts']
    if SCRIPT_TEXT:
        assert moves > 0 and clicks > 0 and keys > 0, f'viewer sent no input: {(moves, clicks, keys)}'
        assert counts['button'] >= 2 and counts['key'] > 0 and counts['mouse_move'] > 0, counts
    point, title = cursor
    assert report['point'] is not None, 'no injected pointer position'
    assert abs(point[0] - report['point'][0]) <= 2 and abs(point[1] - report['point'][1]) <= 2, \
        f'cursor {point} != injected {report["point"]}'
    if SCRIPT_TEXT:
        assert agent_title in title, f'click landed on {title!r}, not the fixture window'
        assert report['typeahead'] == TYPED, f'typeahead {report["typeahead"]!r}'
        assert state['entry'] == TYPED, f'fixture entry {state["entry"]!r}'
        assert state['clicks_seen'], state
    entry = state['entry'] if state else None
    print(f'VERIFY painted={len(paints)} input={counts} cursor={point} window={title!r} '
          f'entry={entry!r}', flush=True)


def main():
    if SCRIPT_TEXT is None:                     # interactive: no fixture window at all
        lines, sent, report = [], {}, {}
        session(None, lines, sent, report)
        verify(lines, sent, report, cursor_window(), None, '')
        print('XJF_CONTROL_SESSION_PASS', flush=True)
        return
    agent = InputAgent()
    assert agent.claim(), 'fixture window could not take the foreground'
    lines, sent, report, failure = [], {}, {}, {}
    done = threading.Event()

    def worker():
        try:
            session(agent, lines, sent, report)
        except Exception as error:  # noqa: BLE001 - reported below
            failure['error'] = error
        finally:
            done.set()

    threading.Thread(target=worker, daemon=True).start()
    agent.pump_until(done.is_set, 200)
    state = {'entry': agent.entry.get(), 'clicks_seen': list(agent.seen['clicks']),
             'keys_seen': ''.join(agent.seen['keys'])}
    cursor = cursor_window()
    print(f'DIAG fixture_rect={window_rect(agent.frame())} cursor={cursor} '
          f'entry={state["entry"]!r} keys={state["keys_seen"]!r}', flush=True)
    agent.close()
    if 'error' in failure:
        print('SESSION_LINES ' + ' | '.join(lines), flush=True)
        raise failure['error']
    verify(lines, sent, report, cursor, state, agent.title)
    print('XJF_CONTROL_SESSION_PASS', flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or not __debug__:
        raise SystemExit('requires xj-f and assertions enabled')
    if sys.argv[1:] == ['--preflight-control']:
        PREFLIGHT = True
    elif sys.argv[1:] == ['--interactive-control']:
        SCRIPT_TEXT = None
    elif sys.argv[1:] != ['--authorized-control-session']:
        raise SystemExit('requires --authorized-control-session, --preflight-control or --interactive-control')
    main()
