import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("(Get-ChildItem 'C:/Users/Administrator/AppData/Local/HermesRtcTrial' -ErrorAction SilentlyContinue | Select-Object Name,LastWriteTime | Out-String)", remote=True))
print(ps("(Get-ScheduledTask -TaskName 'Hermes-Rtc-*' -ErrorAction SilentlyContinue | Select-Object TaskName,State | Out-String)", remote=True))
print(ps("(Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Select-Object Id,Path | Out-String -Width 160)", remote=True))
