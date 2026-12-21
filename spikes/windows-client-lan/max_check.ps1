param([string]$Exe)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class M {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct MONITORINFO { public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);
  [DllImport("user32.dll")] public static extern bool GetMonitorInfo(IntPtr m, ref MONITORINFO mi);
}
"@
$p = Start-Process -FilePath $Exe -ArgumentList '--url','http://127.0.0.1:1/live','--control','127.0.0.1:1','--input','127.0.0.1:2','--cursor-host','127.0.0.1:3','--cursor-shape','host','--cursor-mode','local','--seconds','60' -PassThru
Start-Sleep 5
$p.Refresh()
$h = $p.MainWindowHandle
if ($h -eq 0) { 'no window'; exit }
$r = New-Object M+RECT
[void][M]::GetWindowRect($h, [ref]$r)
[void][M]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 400
[void][M]::SetCursorPos($r.L + 60, $r.T + 10)
Start-Sleep -Milliseconds 250
for ($i = 0; $i -lt 2; $i++) {
  [M]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 40
  [M]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 80
}
Start-Sleep -Milliseconds 900
$r2 = New-Object M+RECT
[void][M]::GetWindowRect($h, [ref]$r2)
$mi = New-Object M+MONITORINFO
$mi.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($mi)
[void][M]::GetMonitorInfo([M]::MonitorFromWindow($h, 2), [ref]$mi)
"zoomed=$([M]::IsZoomed($h))"
"window=$($r2.L),$($r2.T) $($r2.R-$r2.L)x$($r2.B-$r2.T)"
"work  =$($mi.rcWork.L),$($mi.rcWork.T) $($mi.rcWork.R-$mi.rcWork.L)x$($mi.rcWork.B-$mi.rcWork.T)"
try { $p.Kill() } catch {}
