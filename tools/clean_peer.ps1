$ErrorActionPreference = 'SilentlyContinue'
Get-ScheduledTask -TaskName 's32-*' | Unregister-ScheduledTask -Confirm:$false
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
  Where-Object { $_.CommandLine -like '*scratch*s32-*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
"remote-clean tasks=$((Get-ScheduledTask -TaskName 's32-*').Count)"
