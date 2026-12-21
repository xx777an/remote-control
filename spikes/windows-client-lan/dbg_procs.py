import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print('A:', ps("(Get-Process | Where-Object {$_.ProcessName -match 'python|Remote|ffdec'} | Select-Object Id,ProcessName | Out-String -Width 120)", remote=True))
print('B:', ps("(Get-CimInstance Win32_Process -Filter \"Name like '%python%'\" | Select-Object ProcessId,Name | Out-String)", remote=True))
print('C:', ps("(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,OwningProcess | Out-String -Width 100)", remote=True)[:1500])
