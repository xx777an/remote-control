param([string]$Exe, [string]$Log)
$p = Start-Process -FilePath $Exe -ArgumentList '--control','http://127.0.0.1:1','--url','http://127.0.0.1:1/stream' -PassThru -RedirectStandardOutput $Log -RedirectStandardError ($Log + '.err')
Start-Sleep 3
$h = $p.MainWindowHandle
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class RS { [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int w, int ht, uint f); }
"@
$r = New-Object System.Drawing.Rectangle
Add-Type -AssemblyName System.Drawing
[void][RS]::SetWindowPos($h, [IntPtr]::Zero, 100, 100, 900, 600, 0x0004)
Start-Sleep 2
[void][RS]::SetWindowPos($h, [IntPtr]::Zero, 100, 100, 1200, 800, 0x0004)
Start-Sleep 2
try { $p.Kill() } catch {}
Start-Sleep 1
Get-Content -LiteralPath $Log -ErrorAction SilentlyContinue | Select-String 'resized|picture ' | ForEach-Object { $_.Line }
