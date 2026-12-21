"""Prove the product's own rules carry inbound traffic, with the harness rules removed."""
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

APP = 'C:/rtc-numeric/RemoteClientLanTrial'
PY = APP + '/runtime/python.exe'
PORT = 5999

saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
S.DEST = 'Administrator@192.168.6.146'
S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
PYW = PY.replace('/', chr(92))
try:
    # drop the harness-only rules on both machines
    for remote in (False, True):
        if remote:
            S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
            S.DEST = 'Administrator@192.168.6.146'
            S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
        print('harness rules removed', remote,
              S.ps("Get-NetFirewallRule -Name 'Hermes-Rtc-Numeric-Stable*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; "
                   "@(Get-NetFirewallRule -DisplayName 'HermesRtcNumeric*','Hermes-Rtc-Numeric*' -ErrorAction SilentlyContinue).Count",
                   remote=remote).strip()[-40:], flush=True)
    print('rules left:', S.ps("(Get-NetFirewallRule -DisplayName 'HermesRemoteClient-*' | Select-Object -ExpandProperty DisplayName | Sort-Object) -join ','",
                              remote=True)[:300], flush=True)
    S.upload([HERE / 'listen_probe.py'], APP)
    S.ps(f"Get-Process python -ErrorAction SilentlyContinue | Where-Object {{$_.Path -like '{PYW}'}} | Stop-Process -Force -ErrorAction SilentlyContinue; "
         f"([wmiclass]'Win32_Process').Create('\"{PYW}\" \"{(APP + '/listen_probe.py').replace('/', chr(92))}\" {PORT}') | Out-Null",
         remote=True)
    time.sleep(5)
    print('listen state:', S.ps(f"@(Get-NetTCPConnection -State Listen -LocalPort {PORT} -ErrorAction SilentlyContinue).Count", remote=True).strip(), flush=True)
    ok = False
    for attempt in range(3):
        s = socket.socket(); s.settimeout(3)
        try:
            s.connect(('192.168.6.146', PORT)); ok = True
        except OSError as exc:
            print('attempt', attempt, exc, flush=True)
        finally:
            s.close()
        if ok:
            break
        time.sleep(2)
    print('PRODUCT_RULE_CONNECT', 'OK' if ok else 'FAILED', flush=True)
finally:
    S.ps(f"Get-Process python -ErrorAction SilentlyContinue | Where-Object {{$_.Path -like '{PYW}'}} | Stop-Process -Force -ErrorAction SilentlyContinue; 'stopped'", remote=True)
    S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved
