$ErrorActionPreference = 'Continue'
$exe = 'C:\Program Files\ATIPiu Labs\PiuLink Client\piulink.exe'
Start-Process -FilePath $exe -ArgumentList 'stream','xj-f','Desktop','--resolution','1920x1080','--fps','60','--bitrate','20000'
Start-Sleep -Seconds 18
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$out = 'C:\Users\Administrator\Downloads\147-stream.png'
$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
"saved $out $($b.Width)x$($b.Height)"
Get-Process | Where-Object { $_.MainWindowTitle -ne '' } | Select-Object ProcessName, MainWindowTitle | Format-Table -AutoSize | Out-String -Width 100
