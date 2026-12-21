$exe = 'C:\rtc-numeric\RemoteClientLanTrial\viewer\vplenc-combined.exe'
$log = 'C:\Windows\Temp\enc_probe.txt'
"" | Set-Content $log
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Screen]::AllScreens | ForEach-Object { "screen " + $_.DeviceName + " " + $_.Bounds.ToString() + " primary=" + $_.Primary } | Add-Content $log
foreach ($i in 0, 1) {
  "--- output $i ---" | Add-Content $log
  $out = "C:\Windows\Temp\enc_$i.h264"
  $p = Start-Process -FilePath $exe -ArgumentList '--seconds','3','--out',$out,'--output',$i,'--kbps','4000' -NoNewWindow -PassThru -RedirectStandardError "C:\Windows\Temp\enc_${i}_err.txt" -RedirectStandardOutput "C:\Windows\Temp\enc_${i}_out.txt"
  $p.WaitForExit(20000) | Out-Null
  if (-not $p.HasExited) { $p.Kill() }
  "exit=" + $p.ExitCode | Add-Content $log
  (Get-Content "C:\Windows\Temp\enc_${i}_err.txt" -ErrorAction SilentlyContinue | Select-Object -First 8) | Add-Content $log
  (Get-Content "C:\Windows\Temp\enc_${i}_out.txt" -ErrorAction SilentlyContinue | Select-Object -First 8) | Add-Content $log
  if (Test-Path $out) { "bytes=" + (Get-Item $out).Length | Add-Content $log }
}
