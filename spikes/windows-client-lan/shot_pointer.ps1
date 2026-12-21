param([string]$Out)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class P {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][P]::SetProcessDPIAware()
$p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
if (-not $p) { 'NO_WINDOW'; exit }
$h = $p.MainWindowHandle
$r = New-Object P+RECT
[void][P]::GetWindowRect($h, [ref]$r)
# put the pointer over the middle of the picture, then wait for the frame with the sprite to land
[void][P]::SetCursorPos($r.L + [int](($r.R - $r.L) * 0.45), $r.T + [int](($r.B - $r.T) * 0.45))
Start-Sleep -Milliseconds 900
$w = $r.R - $r.L; $ht = $r.B - $r.T
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
$g.Dispose(); $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
"shot $($r.L),$($r.T) ${w}x${ht}"
