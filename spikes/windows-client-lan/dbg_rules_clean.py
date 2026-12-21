import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

script = r"""
$ProgressPreference='SilentlyContinue'
Get-NetFirewallRule -Name 'Hermes-Diag','Hermes-Probe-5987','Hermes-Probe-5993','Hermes-ByPort-*','Hermes-Prog','Hermes-PortOnly','Hermes-Any' -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
$blocks = @(Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object {
    $a = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    $a -and $a.Program -and ($a.Program -match 'hermesrtctrial|RemoteClientLanTrial|rtc-lan-auth9')
}).Count
$blocks | ForEach-Object { }
"left_block_rules=$blocks"
"""
for side in (False, True):
    print('xj-f' if not side else 'peer', ps(script, remote=side)[-120:])
