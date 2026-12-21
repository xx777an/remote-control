$py = 'C:\rtc-numeric\RemoteClientLanTrial\runtime\python.exe'
$out = 'C:\Windows\Temp\rects.txt'
(& $py 'C:\Windows\Temp\probe_rects.py') *>&1 | Set-Content $out
"--- enc output 0 ---" | Add-Content $out
$exe = 'C:\rtc-numeric\RemoteClientLanTrial\viewer\vplenc-new.exe'
$p = Start-Process -FilePath $exe -ArgumentList '--seconds','5','--out','C:\Windows\Temp\r0.h264','--output','0','--kbps','6000' -NoNewWindow -PassThru -RedirectStandardOutput 'C:\Windows\Temp\r0_out.txt' -RedirectStandardError 'C:\Windows\Temp\r0_err.txt'
Start-Sleep -Seconds 10
if (-not $p.HasExited) { "still running -> kill" | Add-Content $out; $p.Kill() } else { "exited=" + $p.ExitCode | Add-Content $out }
(Get-Content 'C:\Windows\Temp\r0_out.txt' -ErrorAction SilentlyContinue | Select-String -Pattern 'adapter|outputs seen|capture|trial capture|DXGI rect|frames_in|FATAL') | Add-Content $out
"--- enc output 1 ---" | Add-Content $out
$q = Start-Process -FilePath $exe -ArgumentList '--seconds','5','--out','C:\Windows\Temp\r1.h264','--output','1','--kbps','6000' -NoNewWindow -PassThru -RedirectStandardOutput 'C:\Windows\Temp\r1_out.txt' -RedirectStandardError 'C:\Windows\Temp\r1_err.txt'
Start-Sleep -Seconds 10
if (-not $q.HasExited) { "still running -> kill" | Add-Content $out; $q.Kill() } else { "exited=" + $q.ExitCode | Add-Content $out }
(Get-Content 'C:\Windows\Temp\r1_out.txt' -ErrorAction SilentlyContinue | Select-String -Pattern 'adapter|outputs seen|capture|trial capture|DXGI rect|frames_in|FATAL') | Add-Content $out
