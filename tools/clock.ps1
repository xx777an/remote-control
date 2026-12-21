Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object System.Windows.Forms.Form
$f.FormBorderStyle = 'None'
$f.StartPosition = 'Manual'
$f.Location = New-Object System.Drawing.Point(80, 80)
$f.Size = New-Object System.Drawing.Size(900, 260)
$f.BackColor = [System.Drawing.Color]::Black
$f.TopMost = $true
$lbl = New-Object System.Windows.Forms.Label
$lbl.Dock = 'Fill'
$lbl.TextAlign = 'MiddleCenter'
$lbl.Font = New-Object System.Drawing.Font('Consolas', 72, [System.Drawing.FontStyle]::Bold)
$lbl.ForeColor = [System.Drawing.Color]::White
$lbl.BackColor = [System.Drawing.Color]::Black
$f.Controls.Add($lbl)
$t = New-Object System.Windows.Forms.Timer
$t.Interval = 10
$t.Add_Tick({ $lbl.Text = (Get-Date).ToString('HH:mm:ss.fff') })
$t.Start()
$f.Show()
[System.Windows.Forms.Application]::DoEvents()
while ($true) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 5 }
