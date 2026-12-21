import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

print(ps("(Get-NetConnectionProfile | Select-Object Name,InterfaceAlias,InterfaceIndex,NetworkCategory,IPv4Connectivity | Format-Table -AutoSize | Out-String)", remote=True))
print(ps("(Get-NetIPAddress -AddressFamily IPv4 | Select-Object IPAddress,InterfaceAlias,InterfaceIndex,PrefixLength | Format-Table -AutoSize | Out-String)", remote=True))
print(ps("(Find-NetRoute -RemoteIPAddress '192.168.6.2' | Select-Object IPAddress,InterfaceAlias,NextHop | Format-Table -AutoSize | Out-String)", remote=True))
print(ps("(Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction,AllowInboundRules,DefaultOutboundAction | Format-Table -AutoSize | Out-String)", remote=True))
print(ps("(Get-NetIPsecRule -ErrorAction SilentlyContinue | Select-Object DisplayName,Enabled | Out-String)", remote=True)[:300])
print(ps("(Get-NetFirewallRule -Action Block -Enabled True -Direction Inbound -ErrorAction SilentlyContinue | Measure-Object).Count", remote=True))
