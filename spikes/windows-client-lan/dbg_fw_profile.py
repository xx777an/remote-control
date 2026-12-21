import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("(Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction,AllowInboundRules,NotifyOnListen | Format-Table -AutoSize | Out-String)", remote=True))
print(ps("(Get-NetFirewallProfile -Profile Public | Get-NetFirewallSetting -ErrorAction SilentlyContinue | Out-String)", remote=True)[:600])
print(ps("(Get-NetConnectionProfile | Select-Object Name,InterfaceAlias,NetworkCategory | Format-Table -AutoSize | Out-String)", remote=True))
