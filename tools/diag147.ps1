$ErrorActionPreference = 'SilentlyContinue'
"=== sessions"
qwinsta
"=== video controllers"
Get-CimInstance Win32_VideoController | ForEach-Object {
    "{0} | status={1} | {2}x{3}@{4} | driver={5}" -f $_.Name, $_.Status, $_.CurrentHorizontalResolution, $_.CurrentVerticalResolution, $_.CurrentRefreshRate, $_.DriverVersion
}
"=== monitors (EDID)"
Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | ForEach-Object {
    "{0} active={1} year={2}" -f ($_.InstanceName), $_.Active, $_.YearOfManufacture
}
"=== display config"
Add-Type -AssemblyName System.Windows.Forms
foreach ($s in [System.Windows.Forms.Screen]::AllScreens) { "$($s.DeviceName) primary=$($s.Primary) $($s.Bounds)" }
"=== last boot / uptime"
(Get-CimInstance Win32_OperatingSystem).LastBootUpTime
"=== power requests"
powercfg /requests
