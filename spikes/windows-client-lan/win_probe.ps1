param([string]$Root, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class ProbeWin {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct MONITORINFO { public int cbSize; public RECT rcMonitor; public RECT rcWork; public int dwFlags; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);
    [DllImport("user32.dll")] public static extern bool GetMonitorInfo(IntPtr m, ref MONITORINFO info);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
[void][ProbeWin]::SetProcessDPIAware()
$rows = @()
foreach ($screen in [System.Windows.Forms.Screen]::AllScreens) {
    $rows += [pscustomobject]@{ kind = 'screen'; name = $screen.DeviceName; bounds = $screen.Bounds.ToString(); working = $screen.WorkingArea.ToString(); primary = $screen.Primary }
}
$app = Join-Path $Root 'RemoteClientLanTrial.exe'
$procs = @(Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $app })
foreach ($p in $procs) {
    $h = $p.MainWindowHandle
    if ($h -eq [IntPtr]::Zero) { $rows += [pscustomobject]@{ kind = 'window'; pid = $p.Id; hwnd = 0; note = 'no main window handle' }; continue }
    $r = New-Object ProbeWin+RECT
    [void][ProbeWin]::GetWindowRect($h, [ref]$r)
    $mon = [ProbeWin]::MonitorFromWindow($h, 2)
    $info = New-Object ProbeWin+MONITORINFO
    $info.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($info)
    [void][ProbeWin]::GetMonitorInfo($mon, [ref]$info)
    $rows += [pscustomobject]@{
        kind = 'window'; pid = $p.Id; hwnd = $h
        rect = "$($r.Left),$($r.Top),$($r.Right),$($r.Bottom)"
        size = "$($r.Right - $r.Left)x$($r.Bottom - $r.Top)"
        visible = [ProbeWin]::IsWindowVisible($h)
        minimized = [ProbeWin]::IsIconic($h)
        dpi = [ProbeWin]::GetDpiForWindow($h)
        monitor_work = "$($info.rcWork.Left),$($info.rcWork.Top),$($info.rcWork.Right),$($info.rcWork.Bottom)"
        on_monitor = ($r.Right -gt $info.rcWork.Left -and $r.Left -lt $info.rcWork.Right -and $r.Bottom -gt $info.rcWork.Top -and $r.Top -lt $info.rcWork.Bottom)
    }
}
$rows | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $Out -Encoding UTF8
'done'
