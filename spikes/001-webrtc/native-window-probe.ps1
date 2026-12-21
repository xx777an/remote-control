$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'native-window-fixture.ps1')
$form = New-Object Windows.Forms.Form
$form.Text = 'Remote Control - local test fixture'
$form.ClientSize = [Drawing.Size]::new(320, 180)
$form.ShowInTaskbar = $false
$form.StartPosition = 'Manual'
$form.Location = [Drawing.Point]::new(40, 40)
$form.BackColor = [Drawing.Color]::Blue
$button = New-Object Windows.Forms.Button
$button.Text = 'Change color'
$button.Location = [Drawing.Point]::new(15, 15)
$button.add_Click({ $form.BackColor = [Drawing.Color]::Green })
$edit = New-Object Windows.Forms.TextBox
$edit.Location = [Drawing.Point]::new(15, 55)
$form.Controls.AddRange([Windows.Forms.Control[]]@($button, $edit))
try {
    $form.Show()
    [Windows.Forms.Application]::DoEvents()
    $before = Get-FixturePixel $form
    if ($before.ToArgb() -ne [Drawing.Color]::Blue.ToArgb()) { throw "Expected blue client pixel; got $before" }
    $other = New-Object Windows.Forms.Form
    try {
        $other.ShowInTaskbar = $false
        $other.Show()
        $wasRejected = $false
        try { Invoke-FixtureClick $other $button } catch { $wasRejected = $_.Exception.Message -eq 'Invalid fixture button' }
        if (!$wasRejected -or $form.BackColor.ToArgb() -ne [Drawing.Color]::Blue.ToArgb()) { throw 'Invalid target was not rejected' }
    } finally { $other.Dispose() }
    Invoke-FixtureClick $form $button
    Invoke-FixtureChar $form $edit ([char]0x4E2D)
    [Windows.Forms.Application]::DoEvents()
    if ($edit.Text -cne [string][char]0x4E2D) { throw 'Expected Unicode character in the native edit control' }
    $after = Get-FixturePixel $form
    if ($after.ToArgb() -ne [Drawing.Color]::Green.ToArgb()) { throw "Expected green client pixel; got $after" }
    Write-Output 'PASS: PrintWindow captured blue then green; invalid target rejected; Win32 mouse messages triggered button; WM_CHAR entered U+4E2D'
} finally {
    $form.Dispose()
}
