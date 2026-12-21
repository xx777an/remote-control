$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'native-window-fixture.ps1')
$form = New-Object Windows.Forms.Form
$form.Text = 'Remote Control - loopback native fixture'
$form.ClientSize = [Drawing.Size]::new(320, 180)
$form.ShowInTaskbar = $false
$form.BackColor = [Drawing.Color]::Blue
$button = New-Object Windows.Forms.Button
$button.Text = 'Change color'
$button.Location = [Drawing.Point]::new(15, 15)
$button.add_Click({ $form.BackColor = [Drawing.Color]::Lime })
$edit = New-Object Windows.Forms.TextBox
$edit.Location = [Drawing.Point]::new(15, 55)
$form.Controls.AddRange([Windows.Forms.Control[]]@($button, $edit))
try {
    $form.Show()
    while ($null -ne ($request = [Console]::ReadLine())) {
        switch -CaseSensitive ($request) {
            'frame' {
                [Windows.Forms.Application]::DoEvents()
                $bitmap = Get-FixtureBitmap $form
                $buffer = New-Object IO.MemoryStream
                try {
                    $bitmap.Save($buffer, [Drawing.Imaging.ImageFormat]::Png)
                    [Console]::WriteLine([Convert]::ToBase64String($buffer.ToArray()))
                } finally { $bitmap.Dispose(); $buffer.Dispose() }
            }
            'fixture:click' { Invoke-FixtureClick $form $button; [Console]::WriteLine('clicked') }
            'fixture:text' {
                Invoke-FixtureChar $form $edit ([char]0x4E2D)
                if ($edit.Text -cne [string][char]0x4E2D) { throw 'Text not delivered' }
                [Console]::WriteLine('typed')
            }
            default { [Console]::WriteLine('rejected') }
        }
    }
} finally { $form.Dispose() }
