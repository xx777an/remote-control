param(
  [int]$Seconds = 170,
  [string]$Tag = 's32-',
  [string]$Out = 'C:\Users\Administrator\AppData\Local\hermes\cache\scratch\dec-cost.csv'
)
# Samples CPU time of the test Edge (filtered by user-data-dir tag) and the GPU VideoDecode
# engine utilisation, once per second. ASCII only: PS 5.1 reads UTF-8-no-BOM as GBK.
$ErrorActionPreference = 'Continue'
"t,edge_cpu_s,videodecode_pct,gpu_pct,procs" | Set-Content -LiteralPath $Out -Encoding ASCII
$start = Get-Date
$prev = @{}
$last = $start
while (((Get-Date) - $start).TotalSeconds -lt $Seconds) {
  $procs = @(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like ('*' + $Tag + '*') })
  $ids = @($procs | ForEach-Object { $_.ProcessId })
  $cpu = 0.0
  foreach ($id in $ids) {
    $p = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($p) { $cpu += $p.CPU }
  }
  # GPU engine counters: instances look like pid_1234_luid_0x..._engtype_VideoDecode
  $vd = 0.0; $gpu = 0.0
  try {
    $c = Get-Counter '\GPU Engine(*)\Utilization Percentage' -ErrorAction Stop
    foreach ($s in $c.CounterSamples) {
      $inst = $s.InstanceName
      $m = [regex]::Match($inst, 'pid_(\d+)')
      if (-not $m.Success) { continue }
      $pid_ = [int]$m.Groups[1].Value
      if ($ids -notcontains $pid_) { continue }
      if ($inst -match 'engtype_VideoDecode') { $vd += $s.CookedValue }
      if ($inst -match 'engtype_3D') { $gpu += $s.CookedValue }
    }
  } catch { }
  $t = [math]::Round(((Get-Date) - $start).TotalSeconds, 1)
  ('{0},{1},{2},{3},{4}' -f $t, [math]::Round($cpu, 2), [math]::Round($vd, 1), [math]::Round($gpu, 1), $ids.Count) | Add-Content -LiteralPath $Out
  Start-Sleep -Milliseconds 900
}
'eof' | Add-Content -LiteralPath $Out
