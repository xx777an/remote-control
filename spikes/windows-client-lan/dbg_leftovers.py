import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("(Get-NetFirewallRule -DisplayName 'Hermes*' | Select-Object Name,DisplayName,Direction,Action,Enabled | Format-Table -AutoSize | Out-String -Width 160)"))
print(ps("(Get-ScheduledTask -TaskName 'Hermes-Rtc-*' | Select-Object TaskName,State | Format-Table -AutoSize | Out-String)"))
