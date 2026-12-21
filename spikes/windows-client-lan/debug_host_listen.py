"""Diagnose why the staged host does not accept the controller's TCP connect."""
import json
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_two_way_windows as V
from stage_pair_trial import HOST, PEER, PEER_NAME, ps, stage
info = stage(two_way=True, unified=True)
print(json.dumps(info), flush=True)
sys.argv[1:] = [info['tag']]
from check_pair_windows import run
try:
    print('arm', run(True, 'arm'), flush=True)
    print('start', run(False, 'start'), flush=True)
    time.sleep(3)
    state = ps("(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
               "Where-Object {$_.LocalPort -eq %d} | Select-Object -First 3 | Out-String)" % info['remote_port'], remote=True)
    print('LISTEN_MATCH:', state or '(none)', flush=True)
    alllisten = ps("(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
                   "Select-Object LocalAddress,LocalPort,OwningProcess | Out-String -Width 120)", remote=True)
    print('LISTEN_ALL:\n', alllisten[:2000], flush=True)
    print('FW:', ps("(Get-NetFirewallRule -Name 'Hermes-Rtc-Verify-*' | Select-Object Name,Enabled,Profile | Out-String)", remote=True)[:800], flush=True)
    print('PROC:', ps("(Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Select-Object Id,SessionId | Out-String)", remote=True)[:400], flush=True)
    print('PYPROC:', ps("(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Select-Object ProcessId,CommandLine | Out-String -Width 200)", remote=True)[:1500], flush=True)
    s = socket.socket(); s.settimeout(4)
    t0 = time.time()
    try:
        s.connect((PEER, info['remote_port'])); print('CONNECT ok in %.2fs' % (time.time()-t0), flush=True)
    except OSError as e:
        print('CONNECT failed %r after %.2fs' % (e, time.time()-t0), flush=True)
    finally:
        s.close()
    print('status', run(True, 'status'), flush=True)
finally:
    for remote in (False, True):
        try:
            print('close', remote, run(remote, 'close'), flush=True)
        except Exception as e:
            print('close failed', remote, e, flush=True)
    print('STAGED_DIRS', info['local'], info['remote'], flush=True)
