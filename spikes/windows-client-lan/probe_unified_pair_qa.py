"""Cross-machine WinForms QA on a disposable copy; never inject OS input or sync media attachments."""
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from stage_pair_trial import HOST, PEER, PEER_NAME, ps, stage, upload
from verify_two_way_windows import inspect, parallel, target_can_receive
from clean_pair_trial import recover


def check(info, cohort, extended, credentials=False, loss_only=False, display_only=False, code_only=False, dual_input=False):
    sys.argv[1:] = [info['tag']]
    from check_pair_windows import LOCAL, SCRIPT, run

    def base(side):
        return info['remote' if side else 'local'].replace(chr(92), '/')

    def device(side):
        return info['remote_code' if side else 'local_code']

    def call(side, action, code=''):
        return run(side, action, code)

    def fixture_pin(side, pin):
        assert re.fullmatch(r'[0-9]{6}', pin)
        # Create an ephemeral test value inside the ACL-protected candidate device directory.
        try:
            assert not ps(f"[IO.File]::WriteAllText('{base(side)}/device/qa-fixture-pin.txt','{pin}')", remote=side)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise RuntimeError('could not stage the disposable test PIN') from None

    def credential_folder(side):
        return f"$c=Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial/credentials/{device(side)}'; "

    def storage(side, statement):
        return ps(credential_folder(side) + statement, remote=side)

    def state(side, text, seconds=9):
        end = time.monotonic() + seconds
        while True:
            last = call(side, 'status')
            if text in last:
                return
            if time.monotonic() > end:
                raise AssertionError(('expected UI state', side, text, last))
            time.sleep(.2)

    def no_view(side):
        path = str(Path(base(side)) / 'viewer/ffdec_client.exe')
        assert ps(f"@(Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {{$_.Path -eq '{path}'}}).Count", remote=side) == '0'

    def direct(side, pin):
        fixture_pin(side, pin)
        call(side, 'fixture-direct', device(not side))

    def presented(side):
        state(side, '正在控制设备', 18)
        state(not side, '对方正在控制本机', 12)
        time.sleep(2)
        metrics = call(side, 'viewer-finish')
        numbers = re.search(r'PRESENTED=(\d+) DECODED=(\d+)', metrics)
        assert numbers and min(map(int, numbers.groups())) > 0, metrics
        parallel(lambda: state(side, '远控窗口已关闭'), lambda: state(not side, '会话已结束'))
        no_view(side)

    def interrupted(side, pin):
        host = not side
        direct(side, pin)
        parallel(lambda: state(side, '正在控制设备', 18), lambda: state(host, '对方正在控制本机', 18))
        time.sleep(2)
        call(side, 'viewer')
        addr, other, key = (PEER, HOST, 'remote_port') if host else (HOST, PEER, 'port')
        reset = SCRIPT.with_name('qa_abort_stream.ps1').read_text(encoding='ascii')
        result = ps(f"& {{\n{reset}\n}} -Root '{base(host)}' -OwnIp '{addr}' "
                    f"-PeerIp '{other}' -Port {info[key]}", remote=host)
        print(result, flush=True)
        assert result.startswith('QA_SOCKET_RESET ')
        parallel(lambda: state(side, '会话已结束', 18), lambda: state(host, '会话已结束', 18))
        no_view(side)
        direct(side, pin)
        presented(side)

    def dual_view(side, host, pin, direction):
        direct(side, pin)
        parallel(lambda: state(side, '正在控制设备', 18), lambda: state(host, '对方正在控制本机', 18))
        time.sleep(2)
        assert call(side, 'display-modes').startswith('QA_DISPLAY_MODES ')
        assert call(side, 'detach-hold').startswith('TWO_VIEWERS_LIVE ')
        # Prove both live viewports route independently. Test returning to
        # the dock before closing the detached window, without sending keys.
        for out in ('0','1'):
            try:
                assert call(host, 'target-start', out).startswith('TARGET_READY foreground=True ')
                assert call(side, 'input-point', out) == 'INPUT_POINT_SENT'
                if not target_can_receive(host, base(host), settle_ms=1800):
                    call(host, 'target-check')
                    raise AssertionError('candidate cursor did not reach the owned target on output '+out)
                receipt = call(side, 'verify-input-return' if out == '1' else 'verify-input', out)
                if out == '1':
                    assert re.fullmatch(r'QA_DUAL_RETURN_FOCUS main=[1-9][0-9]* detached=[1-9][0-9]*', receipt), receipt
                else:
                    assert receipt == 'INPUT_SENT', receipt
                time.sleep(.6)
            finally:
                target = call(host, 'target-result')
            assert target == 'TARGET_EVENTS=CLICK_DOWN,CLICK_UP,KEY_DOWN,KEY_UP', (out,target)
            print('QA_DUAL_VIEW_INPUT', direction, 'output='+out, flush=True)

        assert call(side, 'detach-finish').startswith('DETACHED_PRESENTED=')
        presented(side)
        print('QA_DUAL_VIEW_ROUTED_AND_PRESENTED', direction, flush=True)

    faults = []
    owned = []
    try:
        scripts = [SCRIPT, SCRIPT.with_name('trial_quiet.vbs')]
        if dual_input:
            scripts += [SCRIPT.with_name(s) for s in ('trial_input_target.ps1', 'trial_foreground.ps1')]
        for script in scripts:
            shutil.copy2(script, LOCAL / script.name)
        upload(scripts, base(True))

        for side, addr, other, key in ((False, HOST, PEER, 'port'), (True, PEER, HOST, 'remote_port')):
            rule = 'Hermes-Rtc-Verify-' + info['tag']
            app = str(Path(base(side)) / 'runtime/python.exe')
            ps(f"$ProgressPreference='SilentlyContinue'; New-Item -ItemType File -Path '{base(side)}/verify-viewer.on' | Out-Null; "
               f"New-NetFirewallRule -Name '{rule}' -DisplayName '{rule}' -Direction Inbound -Action Allow "
               f"-Program '{app}' -Protocol TCP -LocalPort {info[key]} -LocalAddress '{addr}' "
               f"-RemoteAddress '{other}' -Profile Any | Out-Null", remote=side)
        parallel(lambda: call(False, 'start'), lambda: call(True, 'start'))
        parallel(lambda: state(False, '可发起连接'), lambda: state(True, '可发起连接'))
        for side in cohort:
            host = not side
            direction = f'{PEER_NAME}->xj-f' if side else f'xj-f->{PEER_NAME}'
            old = f'0{secrets.randbelow(100000):05d}'
            new = f'{100000 + secrets.randbelow(900000):06d}'
            try:
                if credentials or code_only:
                    assert storage(side, 'Test-Path -LiteralPath $c') == 'False', 'credential path already in use'
                    owned.append(side)
                if code_only:
                    call(host, 'arm')
                    state(host, '已提交本机密码')
                    call(side, 'request', device(host))
                    state(host, '请求控制本机')
                    call(host, 'allow')
                    presented(side)
                    assert storage(side, 'Test-Path -LiteralPath $c') == 'False', 'approval unexpectedly persisted credentials'
                    call(side, 'fixture-target', device(host))
                    call(side, 'fixture-remember-code')
                    call(side, 'fixture-saved-request')
                    state(host, '请求控制本机')
                    call(host, 'allow')
                    presented(side)
                    assert storage(side, f"((@(Get-ChildItem -LiteralPath $c -Force).Count -eq 1) -and "
                                         f"([IO.File]::ReadAllText((Join-Path $c 'last')) -ceq '{device(host)}'))") == 'True'
                    call(side, 'close')
                    call(side, 'start')
                    state(side, '可发起连接')
                    call(side, 'fixture-saved-connect')
                    state(side, '请输入对方的 6 位密码')
                    no_view(side)
                    call(side, 'fixture-saved-request')
                    state(host, '请求控制本机')
                    call(host, 'allow')
                    presented(side)
                    call(side, 'fixture-forget')
                    state(side, '已清除此设备的记录')
                    assert storage(side, '(@(Get-ChildItem -LiteralPath $c -Force)).Count') == '0'
                    print('QA_DEVICE_CODE_ONLY_RESTART_CLEAR_AND_RANDOM_PASSWORD_ARM', direction, flush=True)
                    continue
                fixture_pin(host, old)
                call(host, 'fixture-arm')
                state(host, '已提交本机密码')
                if loss_only:
                    interrupted(side, old)
                    print('QA_ABRUPT_LAN_LOSS_REAUTHORIZED_AND_PRESENTED', direction, flush=True)
                    continue
                if display_only:
                    direct(side, old)
                    parallel(lambda: state(side, '正在控制设备', 18), lambda: state(host, '对方正在控制本机', 18))
                    time.sleep(2)
                    assert call(side, 'display-modes').startswith('QA_DISPLAY_MODES ')
                    presented(side)
                    print('QA_DISPLAY_POST_SWITCH_PRESENTED', direction, flush=True)
                    continue
                if dual_input:
                    dual_view(side, host, old, direction)
                    continue
                if extended:
                    for action in ('deny', 'cancel', 'timeout'):
                        call(side, 'request', device(host))
                        state(host, '请求控制本机')
                        no_view(side)
                        if action == 'deny':
                            call(host, 'deny')
                        elif action == 'cancel':
                            call(side, 'end')
                        state(side, '未能建立连接' if action != 'cancel' else '会话已结束', 36)
                        state(host, '会话已结束', 12)
                        no_view(side)
                        print('QA_REQUEST_NOT_ADMITTED', direction, action, flush=True)
                direct(side, old)
                if extended and host is False:
                    state(side, '正在控制设备', 18)
                    time.sleep(2)
                    try:
                        print('QA_DETACHED', direction, call(side, 'detach'), flush=True)
                    except Exception as err:
                        faults.append(err)
                        print('QA_DETACHED_FAILED', direction, flush=True)
                presented(side)
                print('QA_DIRECT_LEADING_ZERO_PRESENTED', direction, flush=True)
                fixture_pin(host, new)
                call(host, 'fixture-arm')
                direct(side, old)
                state(side, '未能建立连接')
                no_view(side)
                print('QA_ROTATED_OLD_PIN_REJECTED', direction, flush=True)
                if credentials:
                    call(side, 'fixture-remember')
                    # Replacing the target edit triggers FillCredential and resets the checkboxes.
                    fixture_pin(side, new)
                    call(side, 'fixture-current-target')
                else:
                    direct(side, new)
                presented(side)
                print('QA_RECONNECT_PRESENTED', direction, flush=True)
                if credentials:
                    relative = f"(Join-Path $c '{device(host)}.dpapi')"
                    assert storage(side, f"((Test-Path -LiteralPath {relative}) -and ((Get-Content -LiteralPath (Join-Path $c 'last') -Raw) -eq '{device(host)}'))") == 'True'
                    call(side, 'close')
                    call(side, 'start')
                    state(side, '可发起连接')
                    call(side, 'fixture-saved-connect')
                    presented(side)
                    call(side, 'fixture-forget')
                    state(side, '已清除此设备的记录')
                    assert storage(side, '(@(Get-ChildItem -LiteralPath $c -Force)).Count') == '0'
                    print('QA_DPAPI_REMEMBER_RESTART_FORGET', direction, flush=True)
            except Exception as err:
                faults.append(err)
                print('QA_DIRECTION_FAILED', direction, type(err).__name__, str(err)[:260], flush=True)
                # Reset only the candidate windows before trying the reverse role.
                parallel(lambda: call(False, 'close'), lambda: call(True, 'close'))
                if side != cohort[-1]:
                    parallel(lambda: call(False, 'start'), lambda: call(True, 'start'))
                    parallel(lambda: state(False, '可发起连接'), lambda: state(True, '可发起连接'))
    finally:
        try:
            parallel(lambda: call(False, 'close'), lambda: call(True, 'close'))
        finally:
            try:
                for side in owned:
                    assert storage(side, "if (Test-Path -LiteralPath $c) { if (@(Get-ChildItem -LiteralPath $c -Force | Where-Object { $_.Name -notin 'last','" + device(not side) + ".dpapi' }).Count) {throw 'unexpected credential directory contents'}; Remove-Item -LiteralPath $c -Recurse -Force }; Test-Path -LiteralPath $c") == 'False'
            finally:
                for label, result in zip(('xj-f', PEER_NAME), parallel(lambda: recover(False, info), lambda: recover(True, info))):
                    print('QA_CLEAN', label, result, flush=True)
    if faults:
        raise ExceptionGroup('unified QA', faults)


if __name__ == '__main__':
    if PEER_NAME != '126k-47lp':
        raise SystemExit('explicit 126k-47lp trial peer required')
    states = parallel(lambda: inspect(False), lambda: inspect(True))
    print('QA_INPUT_DESKTOPS', states, flush=True)
    if any('inputDesktop=Default ' not in state for state in states):
        raise SystemExit('Console unavailable; no candidate was staged.')
    cohort = (True,) if '--peer-controls' in sys.argv else (False,) if '--smoke' in sys.argv else (False, True)
    if '--dual-input' in sys.argv and cohort != (True,):
        raise SystemExit('dual-input needs the two known displays on xj-f; use --peer-controls')
    check(stage(two_way=True, unified=True), cohort, '--extended' in sys.argv,
          '--credentials' in sys.argv, '--loss-only' in sys.argv, '--display-only' in sys.argv,
          '--code-only' in sys.argv, '--dual-input' in sys.argv)
