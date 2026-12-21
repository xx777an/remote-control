"""With only the 126k app running as host, can xj-f discover and TCP-reach it?"""
import asyncio
import os
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER, PEER_NAME, ps, stage
import json
import zipfile

info = stage(two_way=True, unified=True)
sys.argv[1:] = [info['tag']]
from check_pair_windows import run, SCRIPT  # noqa: E402

LOCAL_APP = Path(info['local'])
REMOTE_APP = info['remote']
helpers = [SCRIPT, SCRIPT.with_name('trial_foreground.ps1'), SCRIPT.with_name('trial_input_target.ps1'),
           SCRIPT.with_name('trial_quiet.vbs')]
for h in helpers:
    (LOCAL_APP / h.name).write_bytes(h.read_bytes())
from stage_pair_trial import upload
upload(helpers, REMOTE_APP)
for side in (False, True):
    app = REMOTE_APP if side else LOCAL_APP.as_posix()
    native = (app + '/runtime/python.exe').replace('/', chr(92))
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Rtc-Verify-{info['tag']}' -ErrorAction SilentlyContinue; "
       f"New-NetFirewallRule -Name 'Hermes-Rtc-Verify-{info['tag']}' -DisplayName 'Hermes-Rtc-Verify-{info['tag']}' -Enabled True "
       f"-Direction Inbound -Action Allow -Program '{native}' -Profile Any | Out-Null", remote=side)

try:
    print('launch 126k:', run(True, 'start'), flush=True)
    time.sleep(6)
    print('126k listen:', ps(f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.OwningProcess -ne 0}} | "
                             f"Select-Object LocalAddress,LocalPort,OwningProcess | Where-Object {{$_.LocalAddress -notlike '127.*' -and $_.LocalAddress -ne '::' }} | "
                             f"Sort-Object LocalPort | Out-String)", remote=True)[:800], flush=True)
    print('126k broker:', ps("(Get-Process rtc-lan-auth9 -ErrorAction SilentlyContinue | Select-Object Id | Out-String)", remote=True)[:200], flush=True)
    port = int(ps("(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {$_.LocalAddress -eq '192.168.6.146'} | "
                  "Select-Object -First 1 -ExpandProperty LocalPort)", remote=True).strip() or '0')
    print('port', port, flush=True)
    if port:
        ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Port-{port}' -ErrorAction SilentlyContinue; "
           f"New-NetFirewallRule -Name 'Hermes-Port-{port}' -DisplayName 'Hermes-Port-{port}' -Enabled True -Direction Inbound -Action Allow "
           f"-Protocol TCP -LocalPort {port} -RemoteAddress 192.168.6.2 -Profile Any | Out-Null", remote=True)
        s = socket.socket(); s.settimeout(4)
        try:
            s.connect((PEER, port)); print('TCP_OK_WITH_PORT_RULE', port, flush=True)
        except OSError as exc:
            print('TCP_FAIL_WITH_PORT_RULE', port, exc, flush=True)
        finally:
            s.close()
        ps(f"Remove-NetFirewallRule -Name 'Hermes-Port-{port}' -ErrorAction SilentlyContinue", remote=True)
    code = ps("(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' | "
              "Select-Object -First 1 | Get-Content -Raw | ConvertFrom-Json).device_code", remote=True).strip()
    print('code', code, flush=True)
    sys.path.insert(0, str(LOCAL_APP))
    import lan_discovery
    async def main():
        try:
            addr = await asyncio.wait_for(lan_discovery.resolve(code, listen_address='192.168.6.2', timeout=5), timeout=8)
            print('RESOLVE', addr, flush=True)
            return addr
        except Exception as exc:
            print('RESOLVE_FAIL', type(exc).__name__, exc, flush=True)
            return None
    addr = asyncio.run(main())
    if addr:
        s = socket.socket(); s.settimeout(4)
        try:
            s.connect(tuple(addr)[:2] if isinstance(addr, tuple) else addr)
            print('TCP_OK', addr, flush=True)
        except OSError as exc:
            print('TCP_FAIL', addr, exc, flush=True)
        finally:
            s.close()
finally:
    for side in (False, True):
        try:
            run(side, 'close')
        except Exception as exc:
            print('close failed', side, exc, flush=True)
        ps(f"$ProgressPreference='SilentlyContinue'; Remove-NetFirewallRule -Name 'Hermes-Rtc-Verify-{info['tag']}' -ErrorAction SilentlyContinue; "
           f"Remove-Item -LiteralPath '{(Path(info['remote']).parent if side else LOCAL_APP.parent).as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=side)
    print('CLEANED', flush=True)
