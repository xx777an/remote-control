$m = Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction SilentlyContinue
"monitors=" + ($m | Measure-Object).Count
$m | ForEach-Object {
  $name = -join ($_.UserFriendlyName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ })
  "  " + $name
}
Get-CimInstance Win32_VideoController | ForEach-Object { "gpu=" + $_.Name + " mode=" + $_.VideoModeDescription }
