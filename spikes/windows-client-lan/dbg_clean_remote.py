import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

script = r"""
$ProgressPreference='SilentlyContinue'
Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*HermesRtcTrial*' } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1
Remove-Item -LiteralPath "$env:LOCALAPPDATA\HermesRtcTrial" -Recurse -Force -ErrorAction SilentlyContinue
Get-NetFirewallRule -Name 'Hermes-Rtc-Verify-*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
'remote: dir=' + (Test-Path "$env:LOCALAPPDATA\HermesRtcTrial") + ' procs=' + @(Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue).Count + ' rules=' + @(Get-NetFirewallRule -Name 'Hermes-Rtc-Verify-*' -ErrorAction SilentlyContinue).Count + ' tasks=' + @(Get-ScheduledTask -TaskName 'Hermes-Rtc-*' -ErrorAction SilentlyContinue).Count
"""
print(ps(script, remote=True))
