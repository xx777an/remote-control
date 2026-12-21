$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms
New-Item -ItemType Directory -Force C:\rtc | Out-Null
foreach ($s in [System.Windows.Forms.Screen]::AllScreens) { "$($s.DeviceName) primary=$($s.Primary) $($s.Bounds)" }
"hostname=$env:COMPUTERNAME user=$env:USERNAME"
"session=" + (Get-Process -Id $PID).SessionId
