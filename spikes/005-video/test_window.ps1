Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$form = New-Object System.Windows.Forms.Form
$form.Text = 'Hermes Capture Target'
$form.StartPosition = 'Manual'
$form.Location = New-Object System.Drawing.Point(120, 120)
$form.Size = New-Object System.Drawing.Size(900, 620)
$form.BackColor = [System.Drawing.Color]::Black
$label = New-Object System.Windows.Forms.Label
$label.Dock = 'Fill'
$label.ForeColor = [System.Drawing.Color]::White
$label.Font = New-Object System.Drawing.Font('Consolas', 28)
$label.TextAlign = 'MiddleCenter'
$form.Controls.Add($label)
$script:n = 0
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 16
$timer.Add_Tick({
  $script:n++
  $hue = ($script:n * 3) % 360
  $form.BackColor = [System.Drawing.Color]::FromArgb(0, 40, 90)
  $label.Text = ("frame {0}`n{1} ms" -f $script:n, [DateTime]::Now.ToString('HH:mm:ss.fff'))
  $label.Left = 20 + (($script:n * 7) % 200)
})
$timer.Start()
[System.Windows.Forms.Application]::Run($form)
