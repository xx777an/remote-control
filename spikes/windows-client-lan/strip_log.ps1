param([string]$Exe, [string]$Log)
$p = Start-Process -FilePath $Exe -ArgumentList '--control','http://127.0.0.1:1' -PassThru -RedirectStandardOutput $Log -RedirectStandardError ($Log + '.err') -WindowStyle Minimized
Start-Sleep 5
try { $p.Kill() } catch {}
Start-Sleep 1
Get-Content -LiteralPath $Log -ErrorAction SilentlyContinue | Select-String '\[strip\]' | ForEach-Object { $_.Line }
