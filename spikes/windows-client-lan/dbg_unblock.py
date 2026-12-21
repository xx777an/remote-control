import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

clean = r"""
$ProgressPreference='SilentlyContinue'
$hits = Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object {
    $app = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    $app -and $app.Program -and ($app.Program -match 'hermesrtctrial|RemoteClientLanTrial|rtc-lan-auth9')
}
"matched=" + @($hits).Count
$hits | Remove-NetFirewallRule -ErrorAction SilentlyContinue
"left=" + @(Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object {
    $app = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    $app -and $app.Program -and ($app.Program -match 'hermesrtctrial|RemoteClientLanTrial|rtc-lan-auth9')
}).Count
"""
print(ps(clean, remote=True))
