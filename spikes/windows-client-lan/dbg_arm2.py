"""Arm the staged host and dump its UI state to find why no backend process appears."""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER as REMOTE_PATH, PEER_NAME, ps, stage, upload

info = stage(two_way=True, unified=True)
print(json.dumps(info), flush=True)
sys.argv[1:] = [info['tag']]
from check_pair_windows import LOCAL, SCRIPT, run

remote_root = Path(info['remote']).parent.as_posix()
rule = 'Hermes-Rtc-Verify-' + info['tag']
target = SCRIPT.with_name('trial_input_target.ps1')
foreground = SCRIPT.with_name('trial_foreground.ps1')
quiet = SCRIPT.with_name('trial_quiet.vbs')
for f in (SCRIPT, target, foreground, quiet):
    (LOCAL / f.name).write_bytes(f.read_bytes())
upload([SCRIPT, target, foreground, quiet], info['remote'].replace(chr(92), '/'))
try:
    print('arm:', run(True, 'arm'), flush=True)
    print('start:', run(False, 'start'), flush=True)
    for delay in (1, 5):
        time.sleep(delay)
        print('status host:', run(True, 'status')[:600], flush=True)
        print('procs host:', ps("(Get-CimInstance Win32_Process | Where-Object {$_.Name -in 'python.exe','RemoteClientLanTrial.exe'} | Select-Object ProcessId,Name,CommandLine | Out-String -Width 200)", remote=True)[:1200], flush=True)
        print('listen host:', ps(f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.LocalPort -eq {info['remote_port']}}} | Select-Object LocalAddress,LocalPort,OwningProcess | Out-String)", remote=True)[:400], flush=True)
        print('fw host:', ps(f"(Get-NetFirewallRule -Name '{rule}' | Select-Object Name,Enabled,Direction,Action | Out-String)", remote=True)[:400], flush=True)
    print('status local:', run(False, 'status')[:400], flush=True)
finally:
    for side in (False, True):
        try:
            print('close', side, run(side, 'close'), flush=True)
        except Exception as exc:
            print('close failed', side, exc, flush=True)
    for side in (False, True):
        try:
            ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name '{rule}' -ErrorAction SilentlyContinue; "
               f"Remove-Item -LiteralPath '{(remote_root if side else LOCAL.parent.as_posix())}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
        except Exception as exc:
            print('cleanup failed', side, exc, flush=True)
    print('CLEANED', flush=True)
