"""Timed, one-direction, explicitly scoped AI9 -> xj-f physical-drop QA."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from datetime import datetime, timezone

from clean_pair_trial import recover
from forward_drop_qa_host import PAYLOAD_SIZE, TARGET, fixture_name
from stage_pair_trial import HERE, HOST, PEER, PEER_NAME, ps, stage, upload
from verify_two_way_windows import inspect, parallel

CANDIDATE = HERE / 'out/RemoteClientLanTrial-two-way-audio-drop-window-audio.zip'
SHA256 = 'e5b70ac409acff253ada8e74ee825f142ab3fd8c05ec0e2621de9959c6af7909'
SOURCE = 'qa-forward-drop-source'
SCRIPT = 'forward_drop_qa_windows.ps1'


def phase(info, remote, role, geometry=()):
    root = info['remote' if remote else 'local']
    name = 'Hermes-Rtc-' + info['tag']
    receipt = root + f'/qa-results/drop-qa-{role}.json'
    args = (' -Video @(' + ','.join(map(str, geometry)) + ')') if geometry else ''
    script = f"& '{root}/{SCRIPT}' -Root '{root}' -Role {role}" + args
    code = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    raw = ps(f"$r='{receipt}'; $n='{name}'; $u=(Get-CimInstance Win32_ComputerSystem).UserName; "
             f"if(!$u){{throw 'no console user'}}; Remove-Item -LiteralPath $r,($r+'.tmp') -ErrorAction SilentlyContinue; "
             f"$a=New-ScheduledTaskAction -Execute wscript.exe -Argument '//B //Nologo \"{root}/trial_quiet.vbs\" {code}'; "
             "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited; "
             "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 30); "
             "Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s | Out-Null; "
             "try {Start-ScheduledTask -TaskName $n; $d=[DateTime]::UtcNow.AddSeconds(23); "
             "do {Start-Sleep -Milliseconds 200} until ((Test-Path -LiteralPath $r) -or [DateTime]::UtcNow -gt $d); "
             "if (!(Test-Path -LiteralPath $r)) {throw 'shell phase timed out'}; Get-Content -LiteralPath $r -Raw "
             "} finally {Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $n -Confirm:$false}", remote=remote)
    result = json.loads(raw)
    if 'error' in result:
        raise RuntimeError(f'{role}: {result["error"]}')
    return result


def cleanup(info, prepared):
    # Explorer owns shell windows in a shared PID; close only the exact fixture location.
    def side(remote):
        if prepared:
            try:
                if phase(info, remote, 'close') != {'closed': True}:
                    raise RuntimeError('fixture windows still present')
                print('DROP_WINDOWS_CLOSED', remote, flush=True)
            except (RuntimeError, OSError, ValueError) as exc:
                print('DROP_WINDOW_CLOSE_UNVERIFIED', remote, type(exc).__name__, flush=True)
        try:
            result = recover(remote, info)
        except RuntimeError:
            time.sleep(1.5)
            result = recover(remote, info)
        return result
    for label, result in zip(('xj-f', 'AI9'), parallel(lambda: side(False), lambda: side(True))):
        print('DROP_QA_CLEAN', label, result, flush=True)


def run(info):
    sys.argv[1:] = [info['tag']]
    from check_pair_windows import run as ui
    local, remote = Path(info['local']), info['remote']
    name = fixture_name(info['tag'])
    test_data = bytes(range(251)) * 3001
    assert len(test_data) == PAYLOAD_SIZE
    digest = hashlib.sha256(test_data).hexdigest()
    destination = local / 'qa-forward-drop-shell' / TARGET
    destination.mkdir(parents=True)
    (local / 'qa-results').mkdir()
    fixture = local / 'lan-source-copy'
    fixture.mkdir()
    (fixture / name).write_bytes(test_data)
    ps(f"New-Item -ItemType Directory -Path '{remote}/{SOURCE}','{remote}/qa-results' | Out-Null", remote=True)
    upload([fixture / name], remote + '/' + SOURCE)
    source = remote + '/' + SOURCE + '/' + name
    assert ps(f"(Get-FileHash -LiteralPath '{source}' -Algorithm SHA256).Hash", remote=True).lower() == digest
    old = local / 'lan_backend.py'
    want = hashlib.sha256(old.read_bytes()).hexdigest()
    stored = local / 'lan_backend_unguarded.py'
    old.rename(stored)
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == want
    shutil.copy2(HERE / 'forward_drop_qa_host.py', old)
    (local / 'verify-viewer.on').touch(exist_ok=False)
    ps(f"New-Item -ItemType File -Path '{remote}/verify-viewer.on' | Out-Null", remote=True)
    print('DROP_QA_LOCAL_SOURCE_AND_GUARD_STAGED', flush=True)

    host_rule = 'Hermes-Rtc-Verify-' + info['tag']
    app = local / 'runtime/python.exe'
    ps(f"New-NetFirewallRule -Name '{host_rule}' -DisplayName '{host_rule}' -Direction Inbound -Action Allow -Program '{app}' "
       f"-Protocol TCP -LocalPort {int(info['port'])} -LocalAddress '{HOST}' -RemoteAddress '{PEER}' -Profile Any | Out-Null")
    # Direct GUI control limited to these new WinForms instances. No global input.
    def checked(remote, mode, code=''):
        return ui(remote, mode, code, limited=remote, quiet=True, drop_only=True)

    parallel(lambda: checked(False, 'start'), lambda: checked(True, 'start'))
    checked(False, 'arm')
    guard = local / 'qa-forward-drop.guard.log'
    if not guard.is_file() or guard.read_text().splitlines() != ['ARMED']:
        raise RuntimeError('receiver directory guard did not arm')
    checked(True, 'request', info['local_code'])
    checked(False, 'allow')
    screen = phase(info, False, 'host')
    print('DROP_QA_SHELL_MATCH', json.dumps(screen), flush=True)
    assert isinstance(screen['safeCount'], int) and screen['safeCount'] >= 3
    geometry = tuple(screen['video']) + tuple(screen['point'])
    assert len(geometry) == 4 and all(type(x) is int and 0 < x < 16384 for x in geometry)
    result = checked(True, 'viewer')
    assert re.fullmatch(r'VIEWER [1-9][0-9]* hwnd=[1-9][0-9]* colors=[0-9]+', result)
    assert int(result.rsplit('=', 1)[-1]) > 3
    viewer = phase(info, True, 'controller', geometry)
    assert viewer['aim'].startswith('DROP_AIM_READY ')
    assert str(viewer['viewer']) == result.split()[1]
    # Re-check stock video is still running and the two intended paths match.
    print('DROP_QA_AIM', json.dumps(viewer), flush=True)
    until = time.time() + 240
    print('DROP_QA_READY', json.dumps(dict(file=name, target=TARGET, controller_aim=viewer['point'],
                                          expires=datetime.fromtimestamp(until, timezone.utc).isoformat(), expires_epoch=until)), flush=True)
    target = destination / name
    while time.time() < until:
        if target.is_file():
            landed = target.read_bytes()
            assert landed == test_data
            assert destination.is_dir() and list(destination.iterdir()) == [target]
            assert 'MATCH_RESOLVER' in guard.read_text().splitlines()
            assert ps(f"(Get-FileHash -LiteralPath '{source}' -Algorithm SHA256).Hash", remote=True).lower() == digest
            queued = ps(f"$p='{remote}/ui-viewer.log'; if (Test-Path -LiteralPath $p) {{ [bool](Select-String -LiteralPath $p -SimpleMatch 'file drop: queued' -Quiet) }}", remote=True)
            assert queued == 'True', f'viewer queue not confirmed: {queued!r}'
            print('DROP_QA_PHYSICAL_PASSED', 'bytes='+str(len(landed)), 'sha256='+digest, 'source_retained=1, guard_match=1, pending_parts=0', flush=True)
            return
        time.sleep(0.4)
    print('DROP_QA_EXPIRED_WITHOUT_VERIFIED_FILE', flush=True)
    raise RuntimeError('timed drop window expired')


def main():
    if PEER_NAME != 'ai9h365-880m' or ps('$env:COMPUTERNAME', remote=True).lower() != PEER_NAME:
        raise RuntimeError('not the authorized AI9 controller')
    for console in parallel(lambda: inspect(False), lambda: inspect(True)):
        if 'threadDesktop=Default inputDesktop=Default' not in console or 'logonUI=0' not in console:
            raise RuntimeError('both consoles must be in Default desktop')
    os.environ['RTC_TRIAL_ARCHIVE'] = str(CANDIDATE)
    assert hashlib.sha256(CANDIDATE.read_bytes()).hexdigest() == SHA256
    ref = []
    prepared = False
    try:
        info = stage(two_way=True, unified=True, forward_drop=True, on_prepared=ref.append)
        helpers = [HERE / n for n in (SCRIPT, 'trial_window.ps1', 'trial_quiet.vbs')]
        for f in helpers:
            shutil.copy2(f, info['local'])
        upload(helpers + [HERE / 'out/drop-aim.exe'], info['remote'])
        prepared = True
        run(info)
    finally:
        if ref:
            cleanup(ref[0], prepared)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--recover':
        log = Path(sys.argv[2]).read_text(encoding='utf-8', errors='replace')
        info = next(json.loads(x) for x in log.splitlines() if x.startswith('{"tag": '))
        if not re.fullmatch(r'lan-[0-9a-f]{8}', info.get('tag', '')) or info.get('purpose') != 'forward-drop' or PEER_NAME != 'ai9h365-880m' or info.get('peer_name') != PEER_NAME:
            raise RuntimeError('not a scoped AI9 physical drop receipt')
        if ps('$env:COMPUTERNAME', remote=True).lower() != PEER_NAME:
            raise RuntimeError('not the authorized AI9 controller')
        cleanup(info, 'DROP_QA_LOCAL_SOURCE_AND_GUARD_STAGED' in log and 'DROP_QA_CLEAN' not in log)
    else:
        main()
