$exe = 'C:\rtc-numeric\RemoteClientLanTrial\viewer\vplenc-combined.exe'
$log = 'C:\Windows\Temp\enc_probe2.txt'
"" | Set-Content $log
$p = Start-Process -FilePath $exe -ArgumentList '--seconds','6','--out','C:\Windows\Temp\enc_b.h264','--output','1','--kbps','4000' -NoNewWindow -PassThru -RedirectStandardError 'C:\Windows\Temp\enc_b_err.txt' -RedirectStandardOutput 'C:\Windows\Temp\enc_b_out.txt'
Start-Sleep -Seconds 12
if (-not $p.HasExited) { "still running after 12s -> killing" | Add-Content $log; $p.Kill() } else { "exited code=" + $p.ExitCode | Add-Content $log }
"--- stderr ---" | Add-Content $log
(Get-Content 'C:\Windows\Temp\enc_b_err.txt' -ErrorAction SilentlyContinue) | Add-Content $log
"--- stdout ---" | Add-Content $log
(Get-Content 'C:\Windows\Temp\enc_b_out.txt' -ErrorAction SilentlyContinue) | Add-Content $log
if (Test-Path 'C:\Windows\Temp\enc_b.h264') { "bytes=" + (Get-Item 'C:\Windows\Temp\enc_b.h264').Length | Add-Content $log }
