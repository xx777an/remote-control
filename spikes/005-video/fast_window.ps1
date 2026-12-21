Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace T -Name Timer -MemberDefinition '[DllImport("winmm.dll")] public static extern uint timeBeginPeriod(uint ms);'
[T.Timer]::timeBeginPeriod(1) | Out-Null
$form = New-Object System.Windows.Forms.Form
$form.Text = 'Hermes Fast Target'
$form.StartPosition = 'Manual'
$form.Location = New-Object System.Drawing.Point(2020, 120)
$form.Size = New-Object System.Drawing.Size(900, 620)
$form.BackColor = [System.Drawing.Color]::FromArgb(0, 40, 90)
$label = New-Object System.Windows.Forms.Label
$label.Dock = 'Fill'
$label.ForeColor = [System.Drawing.Color]::White
$label.Font = New-Object System.Drawing.Font('Consolas', 24)
$label.TextAlign = 'MiddleCenter'
$form.Controls.Add($label)
$script:n = [long]0
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1
$timer.Add_Tick({
  $script:n++
  $label.Text = 'redraw ' + $script:n + ' ' + [DateTime]::Now.ToString('HH:mm:ss.fff')
})
$timer.Start()
[System.Windows.Forms.Application]::Run($form)
