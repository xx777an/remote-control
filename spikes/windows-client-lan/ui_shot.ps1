param([string]$Out, [int]$WaitSeconds = 200)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class C {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int w, int ht, uint f);
}
"@
[void][C]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 800
}
if (-not $p) { 'NO_WINDOW'; exit }
Start-Sleep -Seconds 6
$h = $p.MainWindowHandle
# The viewer often opens on the second monitor; a screen copy there comes back black when that
# monitor is asleep, so park it on the primary one first.
[void][C]::SetWindowPos($h, [IntPtr]::Zero, 60, 60, 0, 0, 0x0001 -bor 0x0004)
Start-Sleep -Seconds 3
$r = New-Object C+RECT
[void][C]::GetWindowRect($h, [ref]$r)
$w = $r.R - $r.L; $ht = $r.B - $r.T
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
$g.Dispose()
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
"shot $($r.L),$($r.T) ${w}x${ht}"
