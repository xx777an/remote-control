$ErrorActionPreference = 'SilentlyContinue'
$cs  = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor
$os  = Get-CimInstance Win32_OperatingSystem
"MODEL: {0} {1}" -f $cs.Manufacturer, $cs.Model
"RAM_GB: {0}" -f [math]::Round($cs.TotalPhysicalMemory/1GB,1)
"CPU: {0} cores={1} threads={2}" -f $cpu.Name, $cpu.NumberOfCores, $cpu.NumberOfLogicalProcessors
"OS: {0} {1} build {2}" -f $os.Caption, $os.Version, $os.BuildNumber
Get-CimInstance Win32_VideoController | ForEach-Object {
  "GPU: {0} | drv={1} | {2}x{3}@{4} | vram={5}MB" -f $_.Name, $_.DriverVersion, $_.CurrentHorizontalResolution, $_.CurrentVerticalResolution, $_.CurrentRefreshRate, [math]::Round($_.AdapterRAM/1MB)
}
"SESSION: {0}" -f (Get-Process -Id $PID).SessionId
"CONSOLE_SESSION: {0}" -f (Get-CimInstance Win32_ComputerSystem).UserName
sessions 2>$null
"DPI_LogPixels: {0}" -f (Get-ItemProperty 'HKCU:\Control Panel\Desktop' -Name LogPixels).LogPixels
Get-ItemProperty 'HKCU:\Control Panel\Desktop\PerMonitorSettings\*' | ForEach-Object {
  "DPI_PERMON: {0} => {1}" -f $_.PSChildName, ($_.DpiValue)
}
Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | ForEach-Object {
  $n = ($_.UserFriendlyName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join ''
  "MONITOR: {0} {1}x{2}" -f $n, $_.ScreenWidth, $_.ScreenHeight
}
"POWER: {0}" -f ((Get-CimInstance -Namespace root\wmi -ClassName BatteryStatus).Active)
