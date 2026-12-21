$ErrorActionPreference = 'Stop'
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
}
"@
$p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $p) { 'NO_WINDOW'; exit }
$h = $p.MainWindowHandle
$r = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r)
"before $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T)"
[void][W]::SetCursorPos($r.L + 60, $r.T + 14)
Start-Sleep -Milliseconds 200
[W]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 120
for ($i = 1; $i -le 6; $i++) { [void][W]::SetCursorPos($r.L + 60 + 20 * $i, $r.T + 14 + 12 * $i); Start-Sleep -Milliseconds 40 }
[W]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 300
$r2 = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r2)
"after  $($r2.L),$($r2.T) $($r2.R - $r2.L)x$($r2.B - $r2.T)"
"moved dx=$($r2.L - $r.L) dy=$($r2.T - $r.T)"
