"""Foreground GUI acceptance for the nine-digit (numeric) candidate.

Both machines run the real WinForms client from the same archive, auto-generate
their own identity, connect by nine-digit code + six-digit password, and the
viewer must present decoded frames. Roles are swapped for the second direction.
"""
import json
import os
import secrets
import shutil
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import BASE, PEER, PEER_NAME, REMOTE, ps, upload

ARCHIVE = Path(__import__('os').environ['RTC_TRIAL_ARCHIVE']).resolve(strict=True)
TAG = 'lan-' + secrets.token_hex(4)
LOCAL_APP = BASE / TAG / 'RemoteClientLanTrial'
REMOTE_DIR = REMOTE + '/' + TAG
REMOTE_APP = REMOTE_DIR + '/RemoteClientLanTrial'
RULE = 'Hermes-Rtc-Numeric-' + TAG
sys.argv[1:] = [TAG]

from check_pair_windows import run, SCRIPT  # noqa: E402


def base(side):
    return REMOTE_APP if side else LOCAL_APP.as_posix()


def wait_any(side, texts, seconds=25):
    end = time.monotonic() + seconds
    last = ''
    while time.monotonic() < end:
        last = run(side, 'status')
        if any(text in last for text in texts):
            return last
        time.sleep(0.4)
    raise AssertionError(('state not reached', side, texts, last[:300]))


def wait_state(side, text, seconds=25):
    end = time.monotonic() + seconds
    last = ''
    while time.monotonic() < end:
        last = run(side, 'status')
        if text in last:
            return last
        time.sleep(0.4)
    raise AssertionError(('state not reached', side, text, last[:300]))


def stage():
    LOCAL_APP.parent.mkdir(parents=True)
    with zipfile.ZipFile(ARCHIVE) as z:
        z.extractall(LOCAL_APP.parent)
    ps(f"New-Item -ItemType Directory -Path '{REMOTE_DIR}' -Force | Out-Null", remote=True)
    upload([ARCHIVE], REMOTE_DIR)
    ps(f"Expand-Archive -LiteralPath '{REMOTE_DIR}/{ARCHIVE.name}' -DestinationPath '{REMOTE_DIR}' -Force; "
       f"Remove-Item -LiteralPath '{REMOTE_DIR}/{ARCHIVE.name}' -Force", remote=True)
    helpers = [SCRIPT, SCRIPT.with_name('trial_foreground.ps1'), SCRIPT.with_name('trial_input_target.ps1'),
               SCRIPT.with_name('trial_quiet.vbs'), SCRIPT.with_name('qa_firewall.ps1')]
    for helper in helpers:
        shutil.copy2(helper, LOCAL_APP / helper.name)
    upload(helpers, REMOTE_APP)
    def firewall(side):
        # The client installs its own rules now; the harness only drives that entry point
        # so an unattended run does not stop on the UAC prompt.
        app = base(side)
        # GUI subsystem binaries are not waited on by the shell; ask explicitly.
        out = ps(f"$p=Start-Process -FilePath '{app}/RemoteClientLanTrial.exe' -ArgumentList '--firewall-setup' -Wait -PassThru; "
                 f"'exit=' + $p.ExitCode; if (Test-Path '{app}/firewall.ok') {{ Get-Content '{app}/firewall.ok' }} else {{ 'NO_MARKER' }}",
                 remote=side)
        print('firewall', ('peer' if side else 'xj-f'), out.strip().splitlines()[-1][:90] if out.strip() else 'no output', flush=True)

    # Only one instance can own UDP 49873: stop whatever is already running so the
    # staged copy can bind the discovery port.
    for side in (False, True):
        ps("Get-Process RemoteClientLanTrial,rtc-lan-auth9 -ErrorAction SilentlyContinue | "
           "Stop-Process -Force -ErrorAction SilentlyContinue; 'stopped'", remote=side)
    # A revealed password box persists per Windows account; clear the client's saved
    # display/credential state so a fresh stage always looks like a first run.
    for side in (False, True):
        ps("Remove-Item -LiteralPath (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial') -Recurse -Force -ErrorAction SilentlyContinue; 'cleared'",
           remote=side)
    for side in (False, True):
        firewall(side)


def launch(side):
    return run(side, 'start')


def code(side):
    # authoritative: the identity file the backend loaded
    raw = ps("(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' | "
             "Select-Object -First 1 | Get-Content -Raw | ConvertFrom-Json).device_code", remote=side).strip()
    if not (len(raw) == 9 and raw.isdigit()):
        raise AssertionError(('unexpected device code', raw[:80]))
    return raw


def pin(side):
    return run(side, 'pin').split(' ', 1)[1]


def direction(controller, host):
    print(f'--- controller={"peer" if controller else "xj-f"} host={"xj-f" if controller else "peer"} ({PEER_NAME}) ---', flush=True)
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception:
            pass
        for _ in range(20):
            left = ps("(Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Measure-Object).Count", remote=side).strip()
            if left == '0':
                break
            time.sleep(0.5)
    launch(controller)
    launch(host)
    wait_any(controller, ('空闲', '会话已结束'))
    wait_any(host, ('空闲', '会话已结束'))
    host_code, host_pin = code(host), pin(host)
    print('host code', host_code, 'pin', host_pin, flush=True)
    run(controller, 'numeric-direct', host_code, pin=host_pin)
    try:
        wait_state(controller, '正在控制设备', 12)
    except AssertionError:
        print('controller after fail:', run(controller, 'status')[:260], flush=True)
        print('host after fail:', run(host, 'status')[:260], flush=True)
        print('retry connect', flush=True)
        time.sleep(3)
        run(controller, 'numeric-direct', host_code, pin=host_pin)
        try:
            wait_state(controller, '正在控制设备', 20)
        except AssertionError:
            print('controller after retry:', run(controller, 'status')[:260], flush=True)
            print('host after retry:', run(host, 'status')[:260], flush=True)
            raise
    wait_state(host, '正在控制本机', 20)
    time.sleep(2)
    run(controller, 'focus-viewer')
    before = run(host, 'cursor')
    run(controller, 'mouse-left')
    time.sleep(0.8)
    mid = run(host, 'cursor')
    run(controller, 'mouse-right')
    time.sleep(0.8)
    after = run(host, 'cursor')
    print('host cursor', before, '->', mid, '->', after, flush=True)
    if mid == after:
        raise AssertionError(('input did not move the host cursor', mid))
    metrics = run(controller, 'viewer-finish')
    print('viewer', metrics, flush=True)
    try:
        run(controller, 'end')
    except RuntimeError as exc:
        print('end skipped:', str(exc)[:80], flush=True)
    wait_any(controller, ('会话已结束', '空闲'), 20)
    wait_any(host, ('会话已结束', '空闲'), 20)
    return {'mouse': [before, mid, after], 'viewer': metrics}


def cleanup():
    errors = []
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception as exc:
            errors.append(('close', side, str(exc)[:200]))
        try:
            ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name '{RULE}','{RULE}-broker' -ErrorAction SilentlyContinue; "
               f"Remove-Item -LiteralPath '{REMOTE_DIR if side else (BASE / TAG).as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
        except Exception as exc:
            errors.append(('clean', side, str(exc)[:200]))
    return errors


try:
    stage()
    print('STAGED', TAG, ARCHIVE.name, flush=True)
    only = os.environ.get('RTC_TRIAL_ONLY', '').strip()
    result = {}
    if only != 'second':
        result['126k_to_xjf'] = direction(True, False)
        print('RESULT_PARTIAL', json.dumps(result), flush=True)
    if only != 'first':
        result['xjf_to_126k'] = direction(False, True)
    print('RESULT', json.dumps(result), flush=True)
finally:
    print('cleanup errors', cleanup(), flush=True)
