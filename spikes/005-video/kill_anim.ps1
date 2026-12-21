$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*anim_window*' -and $_.Name -eq 'python.exe' }
foreach ($p in $procs) { Write-Output ("kill " + $p.ProcessId); Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Output ("remaining_anim=" + (@(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*anim_window*' -and $_.Name -eq 'python.exe' }).Count))
