param([string]$Exe)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Z {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
}
"@
$p = Start-Process -FilePath $Exe -ArgumentList '--url','http://127.0.0.1:1/live','--control','127.0.0.1:1','--input','127.0.0.1:2','--cursor-host','127.0.0.1:3','--cursor-shape','host','--cursor-mode','local','--seconds','60' -PassThru
Start-Sleep 5
$p.Refresh()
$h = $p.MainWindowHandle
if ($h -eq 0) { 'no window'; exit }
$r = New-Object Z+RECT
[void][Z]::GetWindowRect($h, [ref]$r)
"rect $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T) zoomed=$([Z]::IsZoomed($h))"
[void][Z]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 400
[void][Z]::SetCursorPos($r.L + 60, $r.T + 10)
Start-Sleep -Milliseconds 250
for ($i = 0; $i -lt 2; $i++) {
  [Z]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
  Start-Sleep -Milliseconds 40
  [Z]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
  Start-Sleep -Milliseconds 80
}
Start-Sleep -Milliseconds 800
"after dblclick zoomed=$([Z]::IsZoomed($h))"
try { $p.Kill() } catch {}
