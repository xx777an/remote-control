param([string]$Exe)
$p = Start-Process -FilePath $Exe -ArgumentList '--control','http://127.0.0.1:1' -PassThru
Start-Sleep 5
$p.Refresh()
"alive=$(-not $p.HasExited) hwnd=$($p.MainWindowHandle) title='$($p.MainWindowTitle)'"
if (-not $p.HasExited) { try { $p.Kill() } catch {} }
