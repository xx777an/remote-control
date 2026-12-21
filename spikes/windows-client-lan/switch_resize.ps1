param([string]$OutDir)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class S {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int w, int ht, uint f);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][S]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds(150)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 800
}
if (-not $p) { 'NO_WINDOW'; exit }
$h = $p.MainWindowHandle
[void][S]::SetForegroundWindow($h)
Start-Sleep -Seconds 6
function Shot($name, $r) {
  $w = $r.R - $r.L; $ht = $r.B - $r.T
  $bmp = New-Object System.Drawing.Bitmap $w, $ht
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
  $g.Dispose(); $bmp.Save((Join-Path $OutDir $name), [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
}
$r = New-Object S+RECT
[void][S]::GetWindowRect($h, [ref]$r)
"rect0 $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T)"
Shot 'sw_0_before.png' $r
# click the 2nd display tab (tabs start at 8 px, 140 px wide)
[void][S]::SetCursorPos($r.L + 8 + 140 + 60, $r.T + 14)
Start-Sleep -Milliseconds 250
[S]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 60
[S]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Seconds 5
$r1 = New-Object S+RECT
[void][S]::GetWindowRect($h, [ref]$r1)
"after switch $($r1.L),$($r1.T) $($r1.R - $r1.L)x$($r1.B - $r1.T)"
Shot 'sw_1_after_switch.png' $r1
[void][S]::SetWindowPos($h, [IntPtr]::Zero, $r1.L, $r1.T, ($r1.R - $r1.L) + 240, ($r1.B - $r1.T) + 130, 0x0004)
Start-Sleep -Seconds 3
$r2 = New-Object S+RECT
[void][S]::GetWindowRect($h, [ref]$r2)
"after resize $($r2.L),$($r2.T) $($r2.R - $r2.L)x$($r2.B - $r2.T)"
Shot 'sw_2_after_resize.png' $r2
