"""Narrow down why xj-f cannot reach 126k's app port but can SSH."""
import os
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault('RTC_TRIAL_PEER_NAME', '126k-47lp')
os.environ.setdefault('RTC_TRIAL_PEER_IP', '192.168.6.146')
from stage_pair_trial import PEER, ps

PORT = 5993


def probe(port, label):
    s = socket.socket(); s.settimeout(3)
    t0 = time.monotonic()
    try:
        s.connect((PEER, port))
        print(f'{label} {port}: OK {1000*(time.monotonic()-t0):.0f}ms', flush=True)
        return True
    except OSError as exc:
        print(f'{label} {port}: {exc}', flush=True)
        return False
    finally:
        s.close()


probe(22, 'ssh')
probe(445, 'smb')
probe(3389, 'rdp')

print('fw state:', ps("(Get-NetFirewallProfile | Select-Object Name,Enabled | Out-String)", remote=True)[:300])

ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -ErrorAction SilentlyContinue; "
   f"New-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -DisplayName 'Hermes-Probe-{PORT}' -Enabled True -Direction Inbound -Action Allow "
   f"-Protocol TCP -LocalPort {PORT} -Profile Any | Out-Null; "
   f"Start-Process powershell -ArgumentList '-NoProfile','-Command',"
   f"'$l=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Any,{PORT});$l.Start();Start-Sleep -Seconds 40;$l.Stop()' -WindowStyle Hidden",
   remote=True)
time.sleep(4)
print('listening:', ps(f"(Get-NetTCPConnection -State Listen -LocalPort {PORT} -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort | Out-String)", remote=True)[:300])
probe(PORT, 'probe(rule on)')
print('disabling firewall temporarily')
ps("Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled False", remote=True)
time.sleep(2)
probe(PORT, 'probe(fw off)')
ps("Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled True", remote=True)
print('firewall restored:', ps("(Get-NetFirewallProfile | Select-Object Name,Enabled | Out-String)", remote=True)[:300])
ps(f"Remove-NetFirewallRule -Name 'Hermes-Probe-{PORT}' -ErrorAction SilentlyContinue", remote=True)
