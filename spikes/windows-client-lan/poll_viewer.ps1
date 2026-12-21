param([string]$Out, [int]$Seconds = 200)
$sw = [Diagnostics.Stopwatch]::StartNew()
$lines = @()
while ($sw.Elapsed.TotalSeconds -lt $Seconds) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($p) { $lines += "{0:n0}s pid={1} hwnd={2} title='{3}'" -f $sw.Elapsed.TotalSeconds, $p.Id, $p.MainWindowHandle, $p.MainWindowTitle }
  else { $lines += "{0:n0}s none" -f $sw.Elapsed.TotalSeconds }
  Start-Sleep -Seconds 5
}
$lines | Out-File -LiteralPath $Out -Encoding UTF8
