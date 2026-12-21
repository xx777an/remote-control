import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

ROOT = 'C:/Users/Administrator/AppData/Local/HermesRtcTrial/lan-f90d68e0/RemoteClientLanTrial'
script = (
    "try { $o = & '" + ROOT + "/trial_window.ps1' -Root '" + ROOT + "' -Mode 'arm' 2>&1 | Out-String; "
    "'OUT['+$o+']' } catch { 'EXC['+$_.Exception.Message+']' }"
)
print('--- arm ---')
print(ps(script, remote=True)[:3000])
print('--- procs ---')
print(ps("(Get-Process RemoteClientLanTrial,python -ErrorAction SilentlyContinue | Select-Object Id,ProcessName,Path | Out-String -Width 160)", remote=True)[:1500])
print('--- listen ---')
print(ps("(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {$_.LocalPort -ge 58990 -and $_.LocalPort -le 59100} | Select-Object LocalAddress,LocalPort,OwningProcess | Out-String)", remote=True)[:800])
