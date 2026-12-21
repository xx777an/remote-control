$ErrorActionPreference = 'Continue'
$out = 'C:\rtc\fix2.txt'
"" | Set-Content $out

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class M2 {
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
$seen = @{}
$i = 0
while ($true) {
    $dm = New-Object M2+DEVMODE
    $dm.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($dm)
    if (-not [M2]::EnumDisplaySettings($dev, $i, [ref]$dm)) { break }
    if ($dm.dmPelsWidth -eq 3840 -and $dm.dmPelsHeight -eq 2160) {
        $k = "$($dm.dmPelsWidth)x$($dm.dmPelsHeight)@$($dm.dmDisplayFrequency) bpp=$($dm.dmBitsPerPel)"
        if (-not $seen.ContainsKey($k)) { $seen[$k] = $i; "available: $k (mode $i)" | Add-Content $out }
    }
    $i++
}
"total modes enumerated: $i" | Add-Content $out

function Apply([int]$w, [int]$h, [int]$hz) {
    $dm = New-Object M2+DEVMODE
    $dm.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($dm)
    $dm.dmFields = 0x00080000 -bor 0x00100000 -bor 0x00400000 -bor 0x00000020
    $dm.dmPelsWidth = $w; $dm.dmPelsHeight = $h; $dm.dmDisplayFrequency = $hz
    $dm.dmPosition.x = 0; $dm.dmPosition.y = 0
    $rc = [M2]::ChangeDisplaySettingsEx($dev, [ref]$dm, [IntPtr]::Zero, 0x00000001, [IntPtr]::Zero)
    "apply ${w}x${h}@${hz} -> rc=$rc" | Add-Content $out
    return $rc
}

$rc = Apply 3840 2160 120
if ($rc -ne 0) { Apply 3840 2160 60 | Out-Null }
Start-Sleep -Seconds 2
Add-Type -AssemblyName System.Windows.Forms
foreach ($s in [System.Windows.Forms.Screen]::AllScreens) { "now: $($s.DeviceName) primary=$($s.Primary) $($s.Bounds)" | Add-Content $out }
