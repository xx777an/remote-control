$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$refs = @([Windows.Forms.Form].Assembly.Location, [Drawing.Bitmap].Assembly.Location)
Add-Type -ReferencedAssemblies $refs -TypeDefinition @'
using System;
using System.Drawing;
using System.Windows.Forms;

public sealed class SampleSurface : Form {
    protected override bool ShowWithoutActivation { get { return true; } }
    public SampleSurface(Rectangle bounds, Color fill) {
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        Bounds = bounds;
        BackColor = fill;
    }
}
'@
if ((Get-Process -Id $PID).SessionId -eq 0) { throw 'An interactive desktop is required' }
. (Join-Path $PSScriptRoot 'DesktopCapture.ps1')
$screen = [Windows.Forms.Screen]::PrimaryScreen
$area = $screen.WorkingArea
try {
    $unexpected = Get-DesktopFrame ([Drawing.Rectangle]::new($screen.Bounds.Right, $screen.Bounds.Top, 1, 1))
    $unexpected.Dispose()
    throw 'Out-of-bounds capture was accepted'
} catch {
    if ($_.Exception.Message -ne 'Region is outside the primary display') { throw }
    Write-Output 'PASS: out-of-bounds capture rejected'
}
$x = $area.Left + 40
$y = $area.Top + 40
$blue = [Drawing.Color]::Blue
$green = [Drawing.Color]::Lime
$back = New-Object SampleSurface ([Drawing.Rectangle]::new($x,$y,100,100)), $blue
$front = New-Object SampleSurface ([Drawing.Rectangle]::new($x+24,$y+24,52,52)), $green
function Assert-Sample($expected, [string]$label) {
    $p = [Drawing.Point]::new($x+50,$y+50)
    for ($i = 0; $i -lt 25; $i++) {
        [Windows.Forms.Application]::DoEvents()
        $frame = Get-DesktopFrame ([Drawing.Rectangle]::new($p.X-15,$p.Y-15,30,30))
        try {
            if ($frame.Width -eq 30 -and $frame.Height -eq 30 -and
                $frame.GetPixel(0,0).ToArgb() -eq $expected.ToArgb() -and
                $frame.GetPixel(29,29).ToArgb() -eq $expected.ToArgb()) {
                Write-Output "PASS: $label"
                return
            }
        } finally { $frame.Dispose() }
        Start-Sleep -Milliseconds 40
    }
    throw "Desktop pixel mismatch: $label"
}
try {
    $back.Show()
    Assert-Sample $blue 'desktop shows blue surface'
    $front.Show()
    Assert-Sample $green 'desktop shows green occluder, not the underlying window'
    $front.Hide()
    Assert-Sample $blue 'desktop shows blue again after occluder removed'
} finally {
    $front.Dispose()
    $back.Dispose()
}
