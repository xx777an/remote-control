"""Identify the real listener process and test progressively broader allow rules."""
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
    row = ps(f"$c=Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.LocalAddress -eq '{PEER}'}} | "
             f"Select-Object -First 1; if ($c) {{ $p=Get-Process -Id $c.OwningProcess; $c.LocalPort.ToString() + '|' + $p.ProcessName + '|' + $p.Path }}",
             remote=True).strip()
    print('listener', row, flush=True)
    port, name, path = row.split('|')
    port = int(port)
    probe(port, 'plain')
    native = path.replace('/', chr(92))
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Prog' -ErrorAction SilentlyContinue; "
       f"New-NetFirewallRule -Name 'Hermes-Prog' -DisplayName 'Hermes-Prog' -Enabled True -Direction Inbound -Action Allow "
       f"-Program '{native}' -Profile Any | Out-Null", remote=True)
    probe(port, 'program rule')
    ps("$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-PortOnly' -ErrorAction SilentlyContinue; "
       "New-NetFirewallRule -Name 'Hermes-PortOnly' -DisplayName 'Hermes-PortOnly' -Enabled True -Direction Inbound -Action Allow "
       f"-Protocol TCP -LocalPort {port} -Profile Any | Out-Null", remote=True)
    probe(port, 'port rule')
    ps("$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Any' -ErrorAction SilentlyContinue; "
       "New-NetFirewallRule -Name 'Hermes-Any' -DisplayName 'Hermes-Any' -Enabled True -Direction Inbound -Action Allow "
       "-Protocol TCP -Profile Any | Out-Null", remote=True)
    probe(port, 'any-tcp rule')
    print('rules:', ps("(Get-NetFirewallRule -Name 'Hermes-*' | Select-Object Name,Enabled,Action | Out-String)", remote=True)[:400])
finally:
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception:
            pass
        ps("$ProgressPreference='SilentlyContinue'; Get-NetFirewallRule -Name 'Hermes-Prog','Hermes-PortOnly','Hermes-Any' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; "
           f"Remove-Item -LiteralPath '{(Path(info['remote']).parent if side else LOCAL_APP.parent).as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
    print('CLEANED', flush=True)
