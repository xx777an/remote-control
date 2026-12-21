$exe = 'C:\rtc-numeric\RemoteClientLanTrial\viewer\vplenc-new.exe'
$log = 'C:\Windows\Temp\enc_new.txt'
"" | Set-Content $log
foreach ($i in 0, 1) {
  "--- output $i ---" | Add-Content $log
  $out = "C:\Windows\Temp\new_$i.h264"
  if (Test-Path $out) { Remove-Item $out -Force }
  $p = Start-Process -FilePath $exe -ArgumentList '--seconds','4','--out',$out,'--output',$i,'--kbps','4000' -NoNewWindow -PassThru -RedirectStandardError "C:\Windows\Temp\new_${i}_err.txt" -RedirectStandardOutput "C:\Windows\Temp\new_${i}_out.txt"
  Start-Sleep -Seconds 9
  if (-not $p.HasExited) { "still running (good sign) -> kill" | Add-Content $log; $p.Kill() } else { "exited code=" + $p.ExitCode | Add-Content $log }
  (Get-Content "C:\Windows\Temp\new_${i}_out.txt" -ErrorAction SilentlyContinue) | Add-Content $log
  (Get-Content "C:\Windows\Temp\new_${i}_err.txt" -ErrorAction SilentlyContinue) | Add-Content $log
  if (Test-Path $out) { "bytes=" + (Get-Item $out).Length | Add-Content $log } else { "no output file" | Add-Content $log }
}
