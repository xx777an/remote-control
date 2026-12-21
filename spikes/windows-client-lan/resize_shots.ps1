param([string]$Out)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class R {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int w, int ht, uint f);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][R]::SetProcessDPIAware()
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
function Shot($path, $r) {
  $w = $r.R - $r.L; $ht = $r.B - $r.T
  $bmp = New-Object System.Drawing.Bitmap $w, $ht
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
  $g.Dispose(); $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
}
$r = New-Object R+RECT
[void][R]::GetWindowRect($h, [ref]$r)
"before $($r.L),$($r.T) $($r.R - $r.L)x$($r.B - $r.T)"
Shot (Join-Path (Split-Path $Out) 'resize_before.png') $r
[void][R]::SetWindowPos($h, [IntPtr]::Zero, $r.L, $r.T, ($r.R - $r.L) + 260, ($r.B - $r.T) + 140, 0x0004)
Start-Sleep -Seconds 3
$r2 = New-Object R+RECT
[void][R]::GetWindowRect($h, [ref]$r2)
"after  $($r2.L),$($r2.T) $($r2.R - $r2.L)x$($r2.B - $r2.T)"
Shot $Out $r2
