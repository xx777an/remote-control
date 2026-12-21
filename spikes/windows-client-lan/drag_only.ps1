param([string]$Out)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class D {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][D]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds(150)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 800
}
if (-not $p) { 'NO_WINDOW'; exit }
Start-Sleep -Seconds 5
$h = $p.MainWindowHandle
[void][D]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 400
$r = New-Object D+RECT
[void][D]::GetWindowRect($h, [ref]$r)
"before $($r.L),$($r.T)"
[void][D]::SetCursorPos($r.L + 40, $r.T + 12)
Start-Sleep -Milliseconds 250
[D]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 150
for ($i = 1; $i -le 8; $i++) { [void][D]::SetCursorPos($r.L + 40 + 12 * $i, $r.T + 12 + 8 * $i); Start-Sleep -Milliseconds 45 }
[D]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 400
$r2 = New-Object D+RECT
[void][D]::GetWindowRect($h, [ref]$r2)
"after  $($r2.L),$($r2.T)"
"moved dx=$($r2.L - $r.L) dy=$($r2.T - $r.T)"
# put it back
[void][D]::SetWindowPos($h, [IntPtr]::Zero, $r.L, $r.T, 0, 0, 0x0001 -bor 0x0004)
