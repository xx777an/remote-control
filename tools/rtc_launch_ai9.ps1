[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Windows.Forms
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$w = [Math]::Min(1600, $b.Width - 80)
$h = [int]($w * 9 / 16)
if ($h -gt ($b.Height - 100)) { $h = $b.Height - 100; $w = [int]($h * 16 / 9) }
$x = [int](($b.Width - $w) / 2)
$y = [int](($b.Height - $h) / 2)
Write-Host "screen $($b.Width)x$($b.Height) -> window $w x $h at $x,$y"
Set-Location C:\rtc
& C:\rtc\rtc_v20.exe --udp 192.168.6.2:8861 --input 192.168.6.2:8850 --control 192.168.6.2:8860 --cursor-host 192.168.6.2:8851 --cursor-shape host --cursor-mode local --x $x --y $y --w $w --h $h --tearing --seconds 3600 2>&1 | Tee-Object -FilePath C:\rtc\run.log
