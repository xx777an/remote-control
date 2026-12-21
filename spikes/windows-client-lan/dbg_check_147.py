"""Read-only check on 147 and the two daily launchers."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print('147:', ps("'procs=' + @(Get-Process RemoteClientLanTrial,rtc-lan-auth9,ffdec_client -ErrorAction SilentlyContinue).Count + "
                "' rules=' + @(Get-NetFirewallRule -DisplayName 'Hermes-Rtc-Numeric*','Hermes-Rtc-Verify*' -ErrorAction SilentlyContinue).Count + "
                "' tasks=' + @(Get-ScheduledTask -TaskName 'Hermes-Rtc-*' -ErrorAction SilentlyContinue).Count + "
                "' identity=' + @(Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2') -Filter 'listen9-*.json' -ErrorAction SilentlyContinue).Count",
                remote=True))
print('147 entry:', ps("(Select-String -Path 'C:\\rtc\\rtc_launch.ps1' -Pattern 'rtc_v\\d+' -ErrorAction SilentlyContinue | Select-Object -First 1).Matches.Value", remote=True))
print('147 bat:', ps("(Select-String -Path 'C:\\rtc\\rtc_control.bat' -Pattern 'ps1' -ErrorAction SilentlyContinue | Select-Object -First 1).Line", remote=True))
