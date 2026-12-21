Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class Q {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT p);
}
"@
[void][Q]::SetProcessDPIAware()
$deadline = (Get-Date).AddSeconds(200)
$p = $null
while ((Get-Date) -lt $deadline) {
  $p = Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  if ($p) { break }
  Start-Sleep -Milliseconds 800
}
if (-not $p) { 'NO_WINDOW'; exit }
Start-Sleep -Seconds 4
$h = $p.MainWindowHandle
$r = New-Object Q+RECT; [void][Q]::GetWindowRect($h, [ref]$r)
"viewer $h rect=$($r.L),$($r.T)-$($r.R),$($r.B)"
$cb = [Q+EnumProc]{
  param($c, $l)
  $cr = New-Object Q+RECT; [void][Q]::GetWindowRect($c, [ref]$cr)
  $sb = New-Object System.Text.StringBuilder 128
  [void][Q]::GetClassName($c, $sb, 128)
  "  child $c class=$($sb.ToString()) rect=$($cr.L),$($cr.T)-$($cr.R),$($cr.B)"
  return $true
}
[void][Q]::EnumChildWindows($h, $cb, [IntPtr]::Zero)
$pt = New-Object Q+POINT
$pt.X = $r.L + 30; $pt.Y = $r.T + 14
$w = [Q]::WindowFromPoint($pt)
$sb2 = New-Object System.Text.StringBuilder 128
[void][Q]::GetClassName($w, $sb2, 128)
"WindowFromPoint($($pt.X),$($pt.Y)) -> $w class=$($sb2.ToString())"
