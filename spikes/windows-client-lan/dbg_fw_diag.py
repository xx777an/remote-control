import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

script = r"""
$ProgressPreference='SilentlyContinue'
$before = @(Get-NetFirewallRule -Name 'Hermes-*' -ErrorAction SilentlyContinue).Count
try {
  New-NetFirewallRule -Name 'Hermes-Diag' -DisplayName 'Hermes-Diag' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -Profile Any -ErrorAction Stop
  'CREATE_OK'
} catch { 'CREATE_FAIL ' + $_.Exception.Message }
$after = @(Get-NetFirewallRule -Name 'Hermes-*' -ErrorAction SilentlyContinue).Count
"before=$before after=$after"
(Get-NetFirewallRule -Name 'Hermes-Diag' -ErrorAction SilentlyContinue | Select-Object Name,Enabled,Action,Profile | Out-String)
"""
print(ps(script, remote=True))
