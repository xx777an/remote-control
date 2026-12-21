"""Open both directions from the same short-lived Windows bundle, never switch shortcuts."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import sys
import time

from stage_pair_trial import HOST, PEER, PEER_NAME, ps, stage, upload
from review_two_way_run import inspect


def parallel(*actions):
    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        pending = [pool.submit(a) for a in actions]
        return [job.result() for job in pending]


def target_can_receive(remote, path, settle_ms=0):
    # Never start a new interactive PowerShell console on the host to read
    # the foreground marker: the probe itself could activate another window.
    if not 0 <= settle_ms <= 2000:
        raise ValueError('invalid fixture settle interval')
    result = ps(f"$r='{path}/input-ready.txt'; $p='{path}/input-pointed.flag'; "
                f"$until=[DateTime]::UtcNow.AddMilliseconds({settle_ms}); do {{ "
                "$ok=((Test-Path -LiteralPath $r) -and (Test-Path -LiteralPath $p) -and "
                "((Get-Date).ToUniversalTime()-(Get-Item -LiteralPath $r).LastWriteTimeUtc).TotalSeconds -lt 1 "
                "-and (Get-Content -LiteralPath $r -Raw) -eq 'True'); "
                "if (!$ok -and [DateTime]::UtcNow -lt $until) {Start-Sleep -Milliseconds 100} "
                "} until ($ok -or [DateTime]::UtcNow -ge $until); "
                f"if ($ok) {{Set-Content -LiteralPath '{path}/input-arm.flag' 'go'; 'TARGET_POINTED'}} "
                "else {'TARGET_NOT_POINTED'}", remote=remote)
    print((PEER_NAME if remote else 'xj-f'), 'guard', result, flush=True)
    return result == 'TARGET_POINTED'


def check(info, controllers=(False, True), game=False, ime=False):
    sys.argv[1:] = [info['tag']]
    from check_pair_windows import SCRIPT, LOCAL, PEER as REMOTE_PATH, run
    errors = []
    rule = 'Hermes-Rtc-Verify-' + info['tag']
    remote_root = Path(info['remote']).parent.as_posix()
    active_windows = False
    allowed = []
    try:
        shutil.copy2(SCRIPT, LOCAL / SCRIPT.name)
        target = SCRIPT.with_name('trial_input_target.ps1')
        foreground = SCRIPT.with_name('trial_foreground.ps1')
        quiet = SCRIPT.with_name('trial_quiet.vbs')
        shutil.copy2(target, LOCAL / target.name)
        shutil.copy2(foreground, LOCAL / foreground.name)
        shutil.copy2(quiet, LOCAL / quiet.name)
        upload([SCRIPT, target, foreground, quiet], REMOTE_PATH.replace(chr(92), '/'))
        parallel(lambda: (LOCAL / 'verify-viewer.on').touch(),
                 lambda: ps(f"New-Item -ItemType File '{info['remote']}/verify-viewer.on' | Out-Null", remote=True))
        if game:
            parallel(lambda: (LOCAL / 'verify-game.on').touch(),
                     lambda: ps(f"New-Item -ItemType File '{info['remote']}/verify-game.on' | Out-Null", remote=True))
        if ime:
            parallel(lambda: (LOCAL / 'verify-ime.on').touch(),
                     lambda: ps(f"New-Item -ItemType File '{info['remote']}/verify-ime.on' | Out-Null", remote=True))
        for remote, addr, peer, port, directory in (
            (False, HOST, PEER, info['port'], info['local']),
            (True, PEER, HOST, info['remote_port'], info['remote']),
        ):
            app = str(Path(directory) / 'runtime/python.exe')
            ps(f"$ProgressPreference='SilentlyContinue'; New-NetFirewallRule -Name '{rule}' -DisplayName '{rule}' -Enabled True "
               f"-Direction Inbound -Action Allow -Program '{app}' -Protocol TCP -LocalPort {port} -LocalAddress '{addr}' "
               f"-RemoteAddress '{peer}' -Profile Any | Out-Null", remote=remote)
            allowed.append(remote)
        for controller in controllers:
            host = not controller
            direction = f'{PEER_NAME} to xj-f' if controller else f'xj-f to {PEER_NAME}'
            active_windows = True
            try:
                parallel(lambda: run(host, 'arm'), lambda: run(controller, 'start'))
                addr, port = (PEER, info['remote_port']) if host else (HOST, info['port'])
                try:
                    ps(f"$ok=$false; $until=[DateTime]::UtcNow.AddSeconds(20); do {{ $c=[Net.Sockets.TcpClient]::new(); try {{ if ($c.ConnectAsync('{addr}',{port}).Wait(800) -and $c.Connected) {{$ok=$true}} }} catch {{}} finally {{$c.Dispose()}}; if (-not $ok) {{Start-Sleep -Milliseconds 400}} }} until ($ok -or [DateTime]::UtcNow -ge $until); if (-not $ok) {{throw 'LAN connect not ready'}}", remote=controller)
                except Exception:
                    diag = ps(f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.LocalPort -eq {port}}} | Select-Object LocalAddress,LocalPort,OwningProcess | Out-String); "
                              f"(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Select-Object ProcessId,CommandLine | Out-String -Width 240)", remote=host)
                    print('HOST_LISTEN_DIAG', (PEER_NAME if host else 'xj-f'), diag[:1500], flush=True)
                    raise
                run(controller, 'request', info['remote_code'] if host else info['local_code'])
                run(host, 'allow')
                time.sleep(4)
                run(host, 'status')
                active = run(host, 'target-start')
                sent = False
                raw = ''
                try:
                    if active.startswith('TARGET_READY foreground=True '):
                        run(controller, 'input-point')
                        if target_can_receive(host, info['remote'] if host else info['local']):
                            action, result = (('verify-game', 'GAME_MESSAGES_SENT') if game else
                                              ('verify-ime', 'IME_KEYS_SENT') if ime else ('verify-input', 'INPUT_SENT'))
                            sent = run(controller, action) == result
                            time.sleep(0.7)
                            if game:
                                path = info['remote'] if host else info['local']
                                raw = ps(f"[IO.File]::ReadAllText('{path}/input-raw.txt')", remote=host)
                                print('QA_RAW_MOUSE', direction, raw, flush=True)
                            elif ime:
                                path = info['remote'] if host else info['local']
                                raw = ps(f"[IO.File]::ReadAllText('{path}/input-ime.txt')", remote=host)
                                print('QA_IME_READBACK', direction, raw, flush=True)
                        else:
                            run(host, 'target-check')
                        run(host, 'host-input-log')
                finally:
                    events = run(host, 'target-result')
                try:
                    run(controller, 'viewer')
                except RuntimeError as error:
                    print('WINDOW_SAMPLE_UNAVAILABLE', str(error)[:160], flush=True)
                    run(controller, 'video-probe')
                metrics = run(controller, 'viewer-finish')
                candidate = dict(item.split('=', 1) for item in metrics.split())
                assert int(candidate['PRESENTED']) > 0 and int(candidate['DECODED']) > 0, metrics
                print('DIRECTION_VIDEO_OK', direction, flush=True)
                if game:
                    data = dict(i.split('=', 1) for i in raw.split())
                    assert sent and events == 'TARGET_EVENTS=ESC_DOWN,ESC_UP', (active, sent, events)
                    assert int(data['RAW_EVENTS']) >= 1 and (data['DX'], data['DY']) == ('36', '5'), data
                    assert data['ACCEL_BEFORE'] == data['ACCEL_NOW'], data
                    print('QA_GAME_MOUSE_1_TO_1_ESCAPE_AND_RESTORE', direction, flush=True)
                elif ime:
                    assert sent and raw in ('IME_LINES=EN,ZH,EN,incomplete','IME_LINES=ZH,EN,ZH,incomplete'), raw
                    print('QA_REMOTE_IME_COMPOSE_AND_RESTORE', direction, flush=True)
                else:
                    assert sent and events == 'TARGET_EVENTS=CLICK_DOWN,CLICK_UP,KEY_DOWN,KEY_UP', (active, sent, events)
                    print('DIRECTION_INPUT_OK', direction, flush=True)
            except Exception as e:
                errors.append(e)
                print('DIRECTION_FAILED', direction, str(e)[:240], flush=True)
                path = info['remote'] if controller else info['local']
                print(ps(f"Get-Content -LiteralPath '{path}/ui-viewer.log' -Head 12 -ErrorAction SilentlyContinue; ''", remote=controller), flush=True)
                print(ps(f"Get-Content -LiteralPath '{path}/ui-viewer.log' -Tail 35 -ErrorAction SilentlyContinue; ''", remote=controller), flush=True)
            finally:
                parallel(lambda: run(False, 'close'), lambda: run(True, 'close'))
                active_windows = False
    finally:
        try:
            if active_windows:
                parallel(lambda: run(False, 'close'), lambda: run(True, 'close'))
        finally:
            failures = []
            for remote in allowed:
                try:
                    ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name '{rule}'; "
                       f"if(Get-NetFirewallRule -Name '{rule}' -ErrorAction SilentlyContinue){{throw 'rule remains'}}", remote=remote)
                except Exception as e:
                    failures.append(e)
            for remote, path in ((False, LOCAL.parent.as_posix()), (True, remote_root)):
                try:
                    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{path}' -Recurse -Force; "
                       f"if(Test-Path -LiteralPath '{path}'){{throw 'stage remains'}}", remote=remote)
                except Exception as e:
                    failures.append(e)
            if failures:
                raise ExceptionGroup('fixture cleanup failed', failures)
            print('TWO_WAY_FIXTURES_CLEAN', flush=True)
    if errors:
        raise ExceptionGroup('two-way video and input verification', errors)


if __name__ == '__main__':
    if PEER_NAME != '126k-47lp':
        raise SystemExit('explicit 126k-47lp trial peer required')
    states = parallel(lambda: inspect(False), lambda: inspect(True))
    for label, state in zip(('xj-f', PEER_NAME), states):
        print('INPUT_DESKTOP', label, state, flush=True)
    if any('inputDesktop=Default ' not in state for state in states):
        raise SystemExit('Both consoles must be on their normal input desktops; no trial was started.')
    check(stage(two_way=True, unified='--unified' in sys.argv),
          (False,) if '--reverse-only' in sys.argv else (False, True), '--game' in sys.argv, '--ime' in sys.argv)
