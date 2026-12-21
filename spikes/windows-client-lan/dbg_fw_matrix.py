"""Decide whether 126k's firewall or the network blocks the app port."""
import os
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER, ps, stage, upload
info = stage(two_way=True, unified=True)
sys.argv[1:] = [info['tag']]
from check_pair_windows import run, SCRIPT  # noqa: E402

LOCAL_APP = Path(info['local'])
helpers = [SCRIPT, SCRIPT.with_name('trial_foreground.ps1'), SCRIPT.with_name('trial_input_target.ps1'),
           SCRIPT.with_name('trial_quiet.vbs')]
for h in helpers:
    (LOCAL_APP / h.name).write_bytes(h.read_bytes())
upload(helpers, info['remote'])


def probe(port, label):
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((PEER, port)); print(label, 'OK', flush=True); return True
    except OSError as exc:
        print(label, exc, flush=True); return False
    finally:
        s.close()


try:
    print('launch', run(True, 'start'), flush=True)
    time.sleep(6)
    port = int(ps(f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.OwningProcess -ne 0}} | "
                  f"Where-Object {{$_.LocalAddress -eq '{PEER}'}} | Select-Object -First 1 -ExpandProperty LocalPort)", remote=True).strip() or 0)
    print('port', port, flush=True)
    probe(port, 'fw-on (no rule)')
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-ByPort-{port}' -ErrorAction SilentlyContinue; "
       f"New-NetFirewallRule -Name 'Hermes-ByPort-{port}' -DisplayName 'Hermes-ByPort-{port}' -Enabled True -Direction Inbound "
       f"-Action Allow -Protocol TCP -LocalPort {port} -Profile Any | Out-Null", remote=True)
    probe(port, 'fw-on (port rule)')
    ps("Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled False", remote=True)
    time.sleep(2)
    probe(port, 'fw-off')
    ps("Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled True", remote=True)
    print('fw restored:', ps("(Get-NetFirewallProfile | Select-Object Enabled | Out-String)", remote=True)[:120])
    print('proc src ip:', ps("(Get-NetTCPConnection -State Listen -LocalPort %d | Select-Object LocalAddress | Out-String)" % port, remote=True)[:120])
finally:
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception:
            pass
        ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-*' -ErrorAction SilentlyContinue | Out-Null; "
           f"Remove-Item -LiteralPath '{(Path(info['remote']).parent if side else LOCAL_APP.parent).as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
    print('CLEANED', flush=True)
