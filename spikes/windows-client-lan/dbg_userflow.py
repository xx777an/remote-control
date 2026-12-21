"""Launch the packaged exe the way a user does (no device dir) and watch its backend."""
import json
import subprocess
import time
from pathlib import Path

APP = Path.home() / 'AppData/Local/hermes/cache/scratch/pkg/RemoteClientLanTrial'
exe = APP / 'RemoteClientLanTrial.exe'
print('device dir exists:', (APP / 'device').exists(), flush=True)
state = Path.home() / 'AppData/Local/hermes/cache/scratch/uistate.json'
proc = subprocess.Popen([str(exe)], cwd=str(APP))
print('started pid', proc.pid, flush=True)
time.sleep(8)
ps = subprocess.run(['powershell', '-NoProfile', '-Command',
                     "(Get-CimInstance Win32_Process | Where-Object {$_.Name -match 'python|RemoteClient'} | "
                     "Select-Object ProcessId,ParentProcessId,Name,CommandLine | Out-String -Width 220);"
                     "(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {$_.OwningProcess -ne 0} | "
                     "Select-Object LocalAddress,LocalPort,OwningProcess | Sort-Object LocalPort | Out-String)"],
                    capture_output=True, text=True)
print(ps.stdout[:3000], flush=True)
proc.terminate()
print('DONE', flush=True)
