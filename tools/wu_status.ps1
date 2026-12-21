$names = 'wuauserv','UsoSvc','BITS','TrustedInstaller'
foreach ($n in $names) {
  $s = Get-Service $n -ErrorAction SilentlyContinue
  if ($s) { Write-Output ("$n=" + $s.Status + "/" + $s.StartType) } else { Write-Output ("$n=missing") }
}
foreach ($n in 'wuauserv','UsoSvc','BITS') {
  try { Start-Service $n -ErrorAction Stop; Write-Output ("started " + $n) }
  catch { Write-Output ("start_fail " + $n + ": " + $_.Exception.Message) }
}
