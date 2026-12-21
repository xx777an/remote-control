param([string]$Dir, [int]$WaitSeconds = 200)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, int dx, int dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int w, int ht, uint f);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
Add-Type -AssemblyName System.Drawing
# Without this every coordinate below is a logical pixel while the window rect is physical:
# the synthetic click landed on the bottom edge of the strip and never reached it.
[void][W]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Sort-Object StartTime -Descending | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 700
}
if (-not $p) { 'NO_WINDOW'; exit }
$h = $p.MainWindowHandle
# Park it on the primary monitor so synthetic input lands on it.
[void][W]::SetWindowPos($h, [IntPtr]::Zero, 120, 120, 0, 0, 0x0001 -bor 0x0004)
Start-Sleep -Seconds 3
[void][W]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 500

function Shot($path) {
  $r = New-Object W+RECT
  [void][W]::GetWindowRect($h, [ref]$r)
  $w = $r.R - $r.L; $ht = $r.B - $r.T
  $bmp = New-Object System.Drawing.Bitmap $w, $ht
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($r.L, $r.T, 0, 0, (New-Object System.Drawing.Size $w, $ht))
  $g.Dispose(); $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
  return "$($r.L),$($r.T) ${w}x${ht}"
}

$before = Shot (Join-Path $Dir 'shot_before.png')
"before $before"
$r = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r)
[void][W]::SetCursorPos($r.L + 30, $r.T + 14)
Start-Sleep -Milliseconds 250
[W]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 150
for ($i = 1; $i -le 8; $i++) { [void][W]::SetCursorPos($r.L + 30 + 15 * $i, $r.T + 14 + 10 * $i); Start-Sleep -Milliseconds 40 }
[W]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 500
$r2 = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r2)
"after  $($r2.L),$($r2.T)"
"moved dx=$($r2.L - $r.L) dy=$($r2.T - $r.T)"

# resize by dragging the right edge
[void][W]::SetCursorPos($r2.R - 2, $r2.T + 200)
Start-Sleep -Milliseconds 250
[W]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 150
for ($i = 1; $i -le 6; $i++) { [void][W]::SetCursorPos($r2.R - 2 + 25 * $i, $r2.T + 200); Start-Sleep -Milliseconds 60 }
[W]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
Start-Sleep -Milliseconds 900
$r3 = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r3)
"resized to $($r3.R - $r3.L)x$($r3.B - $r3.T)"
[void][W]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 400
$after = Shot (Join-Path $Dir 'shot_after.png')
"after-shot $after"
