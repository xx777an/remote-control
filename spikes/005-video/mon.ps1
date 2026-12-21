Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction SilentlyContinue |
  ForEach-Object { 'monitor=' + (($_.UserFriendlyName | Where-Object {$_ -gt 0} | ForEach-Object {[char]$_}) -join '') + ' active=' + $_.Active }
Get-CimInstance Win32_DesktopMonitor | ForEach-Object { 'desktop=' + $_.Name + ' avail=' + $_.Availability }
Get-PnpDevice -Class Monitor -ErrorAction SilentlyContinue | ForEach-Object { 'pnp=' + $_.FriendlyName + ' ' + $_.Status }
