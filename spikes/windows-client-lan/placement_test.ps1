param([string]$Exe, [string]$Out)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class V {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][V]::SetProcessDPIAware()
$p = Start-Process -FilePath $Exe -ArgumentList '--url','http://127.0.0.1:1/live','--control','127.0.0.1:1','--input','127.0.0.1:2','--cursor-host','127.0.0.1:3','--cursor-shape','host','--cursor-mode','local','--seconds','60' -PassThru
Start-Sleep 5
$p.Refresh()
$h = $p.MainWindowHandle
$r = New-Object V+RECT
if ($h -ne 0) { [void][V]::GetWindowRect($h, [ref]$r); "rect $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T)" } else { 'no window' }
try { $p.Kill() } catch {}
