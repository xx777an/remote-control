import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("(Get-Service | Where-Object {$_.DisplayName -match '360|火绒|Huorong|QQ|腾讯|Kingsoft|金山|Norton|McAfee|Kaspersky|ESET|Avast|AVG|Bitdefender|Trend|Sophos|Symantec|Webroot|Windows Defender|Defender' } | Select-Object Name,DisplayName,Status | Out-String -Width 120)", remote=True)[:1500])
print(ps("(Get-CimInstance Win32_Process | Where-Object {$_.Name -match '360|hr|HipsTray|QQPCTray|kxetray|avp|ekrn|msmpeng|NortonSecurity|avastui'} | Select-Object Name,ProcessId | Out-String)", remote=True)[:800])
print(ps("(Get-CimInstance Win32_Product -ErrorAction SilentlyContinue | Where-Object {$_.Name -match '360|火绒|腾讯|金山|Norton|McAfee|Kaspersky|ESET|Avast'} | Select-Object Name | Out-String)", remote=True)[:800])
