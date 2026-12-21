"""Is inbound TCP to 126k blocked for non-SSH programs?"""
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import os
os.environ.setdefault('RTC_TRIAL_PEER_NAME', '126k-47lp')
os.environ.setdefault('RTC_TRIAL_PEER_IP', '192.168.6.146')
from stage_pair_trial import PEER, ps

PORT = 5987
ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -ErrorAction SilentlyContinue; "
   f"New-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -Enabled True -Direction Inbound -Action Allow -Protocol TCP "
   f"-LocalPort {PORT} -Profile Any | Out-Null", remote=True)
print('START', ps(f"Start-Process -FilePath 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe' "
                  f"-ArgumentList '-NoProfile','-Command','$l=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Any,{PORT});$l.Start();"
                  f"Start-Sleep -Seconds 25;$l.Stop()' -WindowStyle Hidden", remote=True))
time.sleep(4)
print('listen?', ps(f"(Get-NetTCPConnection -State Listen -LocalPort {PORT} -ErrorAction SilentlyContinue | Measure-Object).Count", remote=True))
for attempt in range(3):
    s = socket.socket(); s.settimeout(3)
    try:
        s.connect((PEER, PORT))
        print('CONNECT_OK', attempt)
        break
    except OSError as exc:
        print('CONNECT_FAIL', attempt, exc)
    finally:
        s.close()
    time.sleep(1)
ps(f"Remove-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -ErrorAction SilentlyContinue", remote=True)
