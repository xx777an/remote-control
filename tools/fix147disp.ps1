$ErrorActionPreference = 'Continue'
$out = 'C:\rtc\fix1.txt'
"" | Set-Content $out

# 1. ask the OS to power the monitors back on
Add-Type -Namespace W -Name N -MemberDefinition @'
[DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint flags, uint timeout, out IntPtr result);
'@
$r = [IntPtr]::Zero
[W.N]::SendMessageTimeout([IntPtr]0xffff, 0x0112, [IntPtr]0xF170, [IntPtr](-1), 2, 2000, [ref]$r) | Out-Null
"monitor power on broadcast sent" | Add-Content $out

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class M {
  [StructLayout(LayoutKind.Sequential)] public struct POINTL { public int x; public int y; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct DEVMODE {
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName;
    public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra; public int dmFields;
    public POINTL dmPosition; public int dmDisplayOrientation, dmDisplayFixedOutput;
    public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName;
    public short dmLogPixels; public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency;
    public int dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight;
  }
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, int flags, IntPtr param);
}
'@

$dev = '\\.\DISPLAY2'
$dm = New-Object M+DEVMODE
$dm.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($dm)
if ([M]::EnumDisplaySettings($dev, -1, [ref]$dm)) {
    "current: $($dm.dmPelsWidth)x$($dm.dmPelsHeight)@$($dm.dmDisplayFrequency) bpp=$($dm.dmBitsPerPel)" | Add-Content $out
} else { "EnumDisplaySettings(current) failed" | Add-Content $out }

# 2. force a link retrain: drop to 1080p60 then restore the original mode
$origW = $dm.dmPelsWidth; $origH = $dm.dmPelsHeight; $origHz = $dm.dmDisplayFrequency
$tmp = New-Object M+DEVMODE
$tmp.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($tmp)
$tmp.dmFields = 0x00080000 -bor 0x00100000 -bor 0x00400000   # PELSWIDTH|PELSHEIGHT|FREQUENCY
$tmp.dmPelsWidth = 1920; $tmp.dmPelsHeight = 1080; $tmp.dmDisplayFrequency = 60
$rc = [M]::ChangeDisplaySettingsEx($dev, [ref]$tmp, [IntPtr]::Zero, 0x00000001, [IntPtr]::Zero)
"set 1920x1080@60 -> rc=$rc" | Add-Content $out
Start-Sleep -Seconds 4

$back = New-Object M+DEVMODE
$back.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($back)
$back.dmFields = 0x00080000 -bor 0x00100000 -bor 0x00400000 -bor 0x00000020
$back.dmPelsWidth = $origW; $back.dmPelsHeight = $origH; $back.dmDisplayFrequency = $origHz
$back.dmPosition.x = 0; $back.dmPosition.y = 0
$rc2 = [M]::ChangeDisplaySettingsEx($dev, [ref]$back, [IntPtr]::Zero, 0x00000001, [IntPtr]::Zero)
"restore ${origW}x${origH}@${origHz} -> rc=$rc2" | Add-Content $out

Add-Type -AssemblyName System.Windows.Forms
foreach ($s in [System.Windows.Forms.Screen]::AllScreens) { "now: $($s.DeviceName) primary=$($s.Primary) $($s.Bounds)" | Add-Content $out }
