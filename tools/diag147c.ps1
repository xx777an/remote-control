$ErrorActionPreference = 'SilentlyContinue'
$out = 'C:\rtc\diag1.txt'
"" | Set-Content $out
Add-Type -AssemblyName System.Windows.Forms
"=== session $((Get-Process -Id $PID).SessionId) ===" | Add-Content $out
foreach ($s in [System.Windows.Forms.Screen]::AllScreens) {
    "$($s.DeviceName) primary=$($s.Primary) bounds=$($s.Bounds) working=$($s.WorkingArea)" | Add-Content $out
}
"=== GDI devices ===" | Add-Content $out

$sig = @'
using System;
using System.Runtime.InteropServices;
public class Disp {
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct DISPLAY_DEVICE {
    public int cb; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string DeviceName;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceString;
    public int StateFlags;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceID;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceKey;
  }
  [StructLayout(LayoutKind.Sequential)]
  public struct POINTL { public int x; public int y; }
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
  public static extern bool EnumDisplayDevices(string dev, int i, ref DISPLAY_DEVICE dd, int flags);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
}
'@
Add-Type -TypeDefinition $sig

$i = 0
while ($true) {
    $dd = New-Object Disp+DISPLAY_DEVICE
    $dd.cb = [System.Runtime.InteropServices.Marshal]::SizeOf($dd)
    if (-not [Disp]::EnumDisplayDevices($null, $i, [ref]$dd, 0)) { break }
    if ($dd.StateFlags -band 1) {
        $dm = New-Object Disp+DEVMODE
        $dm.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($dm)
        $ok = [Disp]::EnumDisplaySettings($dd.DeviceName, -1, [ref]$dm)
        "$($dd.DeviceName) | $($dd.DeviceString) | flags=$($dd.StateFlags) | mode=${($dm.dmPelsWidth)}x$($dm.dmPelsHeight)@$($dm.dmDisplayFrequency) at $($dm.dmPosition.x),$($dm.dmPosition.y) | ok=$ok" | Add-Content $out
    }
    $i++
}
"=== monitors ===" | Add-Content $out
Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | ForEach-Object {
    "$($_.InstanceName) active=$($_.Active)" | Add-Content $out
}
"done" | Add-Content $out
