import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') | Select-Object Name,Length,LastWriteTime | Format-Table -AutoSize | Out-String", remote=True))
print(ps("Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' | ForEach-Object { $_.Name + ' => ' + ((Get-Content -Raw $_.FullName | ConvertFrom-Json).device_code) }", remote=True))
print(ps("(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -like '192.168.*'} | Select-Object IPAddress,InterfaceAlias | Out-String)", remote=True))
