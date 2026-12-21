$ErrorActionPreference = 'SilentlyContinue'
"=== video idle timeout (AC/DC, seconds; 0 = never)"
powercfg /q SCHEME_CURRENT SUB_VIDEO VIDEOIDLE | Select-String -Pattern 'AC|DC|0x' | ForEach-Object { $_.Line.Trim() }
"=== monitor timeout / hibernate"
powercfg /q SCHEME_CURRENT SUB_VIDEO | Select-String -Pattern 'GUID|0x' | ForEach-Object { $_.Line.Trim() }
"=== last wake"
powercfg /lastwake
"=== displays that DXGI sees in THIS session"
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Screen]::AllScreens | ForEach-Object { "$($_.DeviceName) $($_.Bounds)" }
"=== is the console session locked?"
Get-Process -Name LogonUI -ErrorAction SilentlyContinue | Select-Object Id, SessionId | Format-Table -AutoSize | Out-String
