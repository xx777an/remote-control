$ev = Get-WinEvent -FilterHashtable @{LogName='Application'; StartTime=(Get-Date).AddMinutes(-25)} -ErrorAction SilentlyContinue |
      Where-Object { $_.Message -match 'ffdec_client' } | Select-Object -First 3
if (-not $ev) { 'no crash events' } else {
  foreach ($e in $ev) {
    '--- ' + $e.TimeCreated.ToString('HH:mm:ss') + ' id=' + $e.Id
    ($e.Message -split "`r?`n" | Select-Object -First 6) -join ' | '
  }
}
