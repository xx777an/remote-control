$exe = 'C:\rtc-numeric\RemoteClientLanTrial\viewer\vplenc-combined.exe'
$log = 'C:\Windows\Temp\enc_two.txt'
"" | Set-Content $log
foreach ($i in 0, 1) {
  "--- output $i ---" | Add-Content $log
  $out = "C:\Windows\Temp\two_$i.h264"
  if (Test-Path $out) { Remove-Item $out -Force }
  $p = Start-Process -FilePath $exe -ArgumentList '--seconds','5','--out',$out,'--output',$i,'--kbps','6000' -NoNewWindow -PassThru -RedirectStandardError "C:\Windows\Temp\two_${i}_err.txt" -RedirectStandardOutput "C:\Windows\Temp\two_${i}_out.txt"
  Start-Sleep -Seconds 10
  if (-not $p.HasExited) { "still running -> kill" | Add-Content $log; $p.Kill() } else { "exited=" + $p.ExitCode | Add-Content $log }
  (Get-Content "C:\Windows\Temp\two_${i}_out.txt" -ErrorAction SilentlyContinue | Select-String -Pattern 'outputs seen|capture:|trial capture size|capture source|DXGI rect|frames_in|FATAL') | Add-Content $log
  (Get-Content "C:\Windows\Temp\two_${i}_err.txt" -ErrorAction SilentlyContinue | Select-Object -First 3) | Add-Content $log
}
"--- input_server ---" | Add-Content $log
$py = 'C:\rtc-numeric\RemoteClientLanTrial\runtime\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
$code = 'import sys; sys.path.insert(0,r"C:\rtc-numeric\RemoteClientLanTrial\engine\tools"); import input_server as I; print([I.output_rect(i) for i in range(4)])'
(& $py -c $code) 2>&1 | Add-Content $log
