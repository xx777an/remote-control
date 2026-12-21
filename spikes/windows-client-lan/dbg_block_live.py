"""Does Windows create a per-path Block rule when the app first listens?"""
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
native = (info['remote'] + '/runtime/python.exe').replace('/', chr(92))
ps(f"$ProgressPreference='SilentlyContinue'; New-NetFirewallRule -Name 'Hermes-Allow-{info['tag']}' -DisplayName 'Hermes-Allow-{info['tag']}' "
   f"-Enabled True -Direction Inbound -Action Allow -Program '{native}' -Profile Any | Out-Null", remote=True)


def probe(port, label):
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((PEER, port)); print(label, 'OK', flush=True); return True
    except OSError as exc:
        print(label, exc, flush=True); return False
    finally:
        s.close()


blockq = ("$n=0; Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object { "
          "$a=$_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; "
          f"if ($a -and $a.Program -like '*{info['tag']}*') {{ $n++; $_.Name; $_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue }} }}; "
          "'removed=' + $n")
try:
    print('launch', run(True, 'start'), flush=True)
    time.sleep(6)
    port = int(ps(f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.LocalAddress -eq '{PEER}'}} | "
                  f"Select-Object -First 1 -ExpandProperty LocalPort)", remote=True).strip() or 0)
    print('port', port, flush=True)
    probe(port, 'first probe')
    print('block cleanup:', ps(blockq, remote=True)[-300:], flush=True)
    time.sleep(1)
    probe(port, 'after block cleanup')
finally:
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception:
            pass
        ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Allow-{info['tag']}' -ErrorAction SilentlyContinue; "
           f"Remove-Item -LiteralPath '{(Path(info['remote']).parent if side else LOCAL_APP.parent).as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
    print('CLEANED', flush=True)
