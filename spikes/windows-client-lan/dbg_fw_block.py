import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print('--- block rules ---')
print(ps("(Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | Select-Object -First 15 Name,DisplayName,Direction,Profile | Format-Table -AutoSize | Out-String)", remote=True)[:1500])
print('--- hermes rules ---')
print(ps("(Get-NetFirewallRule -DisplayName 'Hermes*' -ErrorAction SilentlyContinue | Select-Object Name,Enabled,Direction,Action,Profile | Format-Table -AutoSize | Out-String)", remote=True)[:1200])
print('--- policy store ---')
print(ps("(Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name,Enabled,DefaultInboundAction,AllowInboundRules | Format-Table -AutoSize | Out-String)", remote=True)[:800])
