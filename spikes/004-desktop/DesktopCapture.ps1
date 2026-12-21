# Local proof only. The caller owns the returned in-memory bitmap.
Add-Type -AssemblyName System.Drawing,System.Windows.Forms

function Get-DesktopFrame {
    param([Parameter(Mandatory)][Drawing.Rectangle]$Region)
    if ((Get-Process -Id $PID).SessionId -eq 0) { throw 'Session 0 cannot sample the interactive desktop' }
    $bounds = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    if ($Region.Width -lt 1 -or $Region.Height -lt 1 -or
        $Region.Left -lt $bounds.Left -or $Region.Top -lt $bounds.Top -or
        ([long]$Region.X + $Region.Width) -gt $bounds.Right -or
        ([long]$Region.Y + $Region.Height) -gt $bounds.Bottom) {
        throw 'Region is outside the primary display'
    }
    $bitmap = [Drawing.Bitmap]::new($Region.Width, $Region.Height)
    try {
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        try { $graphics.CopyFromScreen($Region.Location, [Drawing.Point]::Empty, $Region.Size) }
        finally { $graphics.Dispose() }
        return $bitmap
    } catch {
        $bitmap.Dispose()
        throw
    }
}
