param([string]$Out)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class K {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][K]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds(150)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 800
}
if (-not $p) { 'NO_WINDOW'; exit }
$h = $p.MainWindowHandle
Start-Sleep -Seconds 6
$r = New-Object K+RECT
[void][K]::GetWindowRect($h, [ref]$r)
"rect $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T)"
"zoomed0 $([K]::IsZoomed($h))"
$w = $r.R - $r.L; $ht = $r.B - $r.T
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
$g.Dispose(); $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
# double-click the caption
[void][K]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 400
[void][K]::SetCursorPos($r.L + 70, $r.T + 12)
Start-Sleep -Milliseconds 200
for ($i = 0; $i -lt 2; $i++) {
  [K]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
  Start-Sleep -Milliseconds 40
  [K]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
  Start-Sleep -Milliseconds 90
}
Start-Sleep -Milliseconds 700
"zoomed1 $([K]::IsZoomed($h))"
$r2 = New-Object K+RECT
[void][K]::GetWindowRect($h, [ref]$r2)
"rect2 $($r2.L),$($r2.T) $($r2.R - $r2.L)x$($r2.B - $r2.T)"
