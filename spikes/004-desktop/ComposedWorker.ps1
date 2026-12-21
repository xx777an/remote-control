# Private pipe worker. Only known test pixels can leave this process.
param([switch]$SystemInput, [switch]$FullScreen)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'DesktopCapture.ps1')
if ((Get-Process -Id $PID).SessionId -eq 0) { throw 'Interactive session required' }
$refs = @([Windows.Forms.Form].Assembly.Location, [Drawing.Bitmap].Assembly.Location)
Add-Type -ReferencedAssemblies $refs -TypeDefinition @'
using System.Drawing;
using System.Windows.Forms;
public sealed class ProbeTile : Form {
    private readonly bool allowActivation;
    public int ClickCount { get; private set; }
    public int TextCount { get; private set; }
    protected override bool ShowWithoutActivation { get { return !allowActivation; } }
    public ProbeTile(Rectangle rect, Color color, bool allowActivation) {
        this.allowActivation = allowActivation;
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        Bounds = rect;
        BackColor = color;
    }
    protected override void OnMouseClick(MouseEventArgs e) {
        base.OnMouseClick(e);
        if (allowActivation && e.Button == MouseButtons.Left) { ++ClickCount; BackColor=Color.Lime; }
    }
    protected override void OnKeyPress(KeyPressEventArgs e) {
        base.OnKeyPress(e);
        if (allowActivation && e.KeyChar == 0x4E2D) { ++TextCount; BackColor=Color.Blue; }
    }
    public static bool Matches(Bitmap frame, int expected) {
        for (int y=0; y<frame.Height; ++y)
            for (int x=0; x<frame.Width; ++x)
                if (frame.GetPixel(x,y).ToArgb()!=expected) return false;
        return true;
    }
}
'@
if ($SystemInput) { Add-Type -ReferencedAssemblies $refs -Path (Join-Path $PSScriptRoot 'FixtureInput.cs') }
$area = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$x = $area.Left + 40
$y = $area.Top + 40
$crop = [Drawing.Point]::new(40,40)
$blue = [Drawing.Color]::Blue
$green = [Drawing.Color]::Lime
$back = [ProbeTile]::new([Drawing.Rectangle]::new($x,$y,110,110), $blue, $SystemInput.IsPresent)
$front = [ProbeTile]::new([Drawing.Rectangle]::new($x+25,$y+25,65,65), $green, $false)
$expected = $blue.ToArgb()
function Wait-FixtureEvent([scriptblock]$Received, [int]$Limit=30, [string]$Failure='Windows input event did not reach the fixture') {
    for ($i=0; $i -lt $Limit; ++$i) {
        [Windows.Forms.Application]::DoEvents()
        if (& $Received) { return }
        Start-Sleep -Milliseconds 20
    }
    throw $Failure
}
try {
    if ($SystemInput) {
        $back.Text = 'Remote Input Test'
        $back.FormBorderStyle = [Windows.Forms.FormBorderStyle]::FixedToolWindow
        $back.ClientSize = [Drawing.Size]::new(180,110)
    }
    $back.Show()
    if ($SystemInput) { $back.Activate() }
    [Windows.Forms.Application]::DoEvents()
    while ($null -ne ($line = [Console]::ReadLine())) {
        switch -CaseSensitive ($line) {
            'fixture:click' {
                if ($SystemInput) {
                    $focusWait = [Diagnostics.Stopwatch]::StartNew()
                    while (![FixtureInput]::CanSend($back.Handle) -and $focusWait.Elapsed.TotalSeconds -lt 120) {
                        [Windows.Forms.Application]::DoEvents()
                        Start-Sleep -Milliseconds 20
                    }
                    if (![FixtureInput]::CanSend($back.Handle)) { [Console]::WriteLine('focus-required'); return }
                    $before = $back.ClickCount
                    $point = $back.PointToScreen([Drawing.Point]::new(60,60))
                    if (![FixtureInput]::Click($back.Handle,$point)) { throw ('Mouse injection refused: ' + [FixtureInput]::Status($back.Handle,$point)) }
                    Wait-FixtureEvent { $back.ClickCount -eq ($before+1) }
                } else { $front.Show() }
                $expected = $green.ToArgb()
                [Console]::WriteLine('clicked')
            }
            'fixture:text' {
                if (!$SystemInput) { [Console]::WriteLine('rejected'); break }
                $before = $back.TextCount
                if (![FixtureInput]::TypeFixtureChar($back.Handle)) { throw 'Keyboard injection refused: test window must own foreground' }
                Wait-FixtureEvent { $back.TextCount -eq ($before+1) }
                $expected = $blue.ToArgb()
                [Console]::WriteLine('typed')
            }
            'fixture:wrong-target' {
                if (!$SystemInput) { [Console]::WriteLine('rejected'); break }
                if ([FixtureInput]::TypeFixtureChar([IntPtr]::Zero)) { throw 'Invalid target was accepted' }
                [Console]::WriteLine('wrong-target-refused')
            }
            'frame' {
                if ($FullScreen) {
                    $region = [Windows.Forms.Screen]::PrimaryScreen.Bounds
                    $probe = [Drawing.Rectangle]::new($back.PointToScreen([Drawing.Point]::new(60,60)),[Drawing.Size]::new(1,1))
                } else {
                    $region = [Drawing.Rectangle]::new($back.PointToScreen($crop),[Drawing.Size]::new(32,24))
                    $probe = $region
                }
                $found = $false
                for ($i=0; $i -lt 25 -and !$found; $i++) {
                    [Windows.Forms.Application]::DoEvents()
                    $check = Get-DesktopFrame $probe
                    try {
                        if ($check.GetPixel(0,0).ToArgb() -ne $expected) { Start-Sleep -Milliseconds 40; continue }
                    } finally { $check.Dispose() }
                    $bitmap = Get-DesktopFrame $region
                    try {
                        if ($FullScreen -or [ProbeTile]::Matches($bitmap,$expected)) {
                            $buffer = [IO.MemoryStream]::new()
                            try {
                                $bitmap.Save($buffer,[Drawing.Imaging.ImageFormat]::Png)
                                [Console]::WriteLine([Convert]::ToBase64String($buffer.ToArray()))
                                $found = $true
                            } finally { $buffer.Dispose() }
                        }
                    } finally { $bitmap.Dispose() }
                    if (!$found) { Start-Sleep -Milliseconds 40 }
                }
                if (!$found) { throw 'Unexpected visible pixels: no frame sent' }
            }
            'meta' {
                $screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
                $center = $back.PointToScreen([Drawing.Point]::new(60,60))
                $inv = [Globalization.CultureInfo]::InvariantCulture
                $fx = [double](($center.X - $screen.Left)/$screen.Width)
                $fy = [double](($center.Y - $screen.Top)/$screen.Height)
                [Console]::WriteLine($fx.ToString('R',$inv) + ' ' + $fy.ToString('R',$inv))
            }
            default { [Console]::WriteLine('rejected') }
        }
    }
} finally {
    $front.Dispose()
    $back.Dispose()
}
