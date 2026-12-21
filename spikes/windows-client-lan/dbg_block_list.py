import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

script = r"""
$rows = Get-NetFirewallRule -Action Block -Enabled True -Direction Inbound -ErrorAction SilentlyContinue | ForEach-Object {
    $a = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    $p = $_ | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue
    '{0} | prog={1} | proto={2} port={3} | profile={4}' -f $_.Name.Substring(0,[Math]::Min(24,$_.Name.Length)), $a.Program, $p.Protocol, $p.LocalPort, $_.Profile
}
$rows -join "`n"
"""
print(ps(script, remote=True))
