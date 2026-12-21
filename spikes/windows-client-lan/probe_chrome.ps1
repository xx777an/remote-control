param([string]$Exe, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class Cap2 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);
    [DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr h, int id);
}
"@
$p = Start-Process -FilePath $Exe -ArgumentList '--control','http://127.0.0.1:1','--url','http://127.0.0.1:1/stream' -PassThru
Start-Sleep 4
$p.Refresh()
$h = $p.MainWindowHandle
if ($h -eq 0) { Set-Content -LiteralPath $Out -Value 'NO_WINDOW'; $p.Kill(); exit 0 }
$wr = New-Object Cap2+RECT; [void][Cap2]::GetWindowRect($h, [ref]$wr)
$cr = New-Object Cap2+RECT; [void][Cap2]::GetClientRect($h, [ref]$cr)
$w = $wr.Right - $wr.Left; $ht = $wr.Bottom - $wr.Top
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$dc = $g.GetHdc(); [void][Cap2]::PrintWindow($h, $dc, 2); $g.ReleaseHdc($dc); $g.Dispose()
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
"window=${w}x${ht} client=$($cr.Right)x$($cr.Bottom) caption=$(($ht - $cr.Bottom))" | Set-Content -LiteralPath $Out.replace('.png','.txt')
Start-Sleep 1
$p.Kill()
