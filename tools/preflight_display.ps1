$ErrorActionPreference = 'Continue'
$intel = Get-PnpDevice -Class Display | Where-Object { $_.FriendlyName -like '*Intel*' }
foreach ($d in $intel) {
  Write-Output ("INTEL status=" + $d.Status + " instance=" + $d.InstanceId)
  $ver = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverVersion -ErrorAction SilentlyContinue
  $inf = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverInfPath -ErrorAction SilentlyContinue
  $prov = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverProvider -ErrorAction SilentlyContinue
  $date = Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName DEVPKEY_Device_DriverDate -ErrorAction SilentlyContinue
  Write-Output ("  version=" + $ver.Data + " inf=" + $inf.Data + " provider=" + $prov.Data + " date=" + $date.Data)
}
$vdd = Get-PnpDevice -InstanceId 'ROOT\DISPLAY\0003' -ErrorAction SilentlyContinue
if ($vdd) {
  $code = (Get-PnpDeviceProperty -InstanceId 'ROOT\DISPLAY\0003' -KeyName DEVPKEY_Device_ProblemCode -ErrorAction SilentlyContinue).Data
  Write-Output ("VDD status=" + $vdd.Status + " problem=" + $code)
}
Add-Type -AssemblyName System.Windows.Forms
$screen = [System.Windows.Forms.Screen]::PrimaryScreen
Write-Output ("screen=" + $screen.Bounds.Width + "x" + $screen.Bounds.Height)
Write-Output ("drivers_matching_intel:")
pnputil /enum-drivers | Select-String -Pattern 'oem\d+\.inf|iigd' -Context 0,0 | ForEach-Object { $_.Line.Trim() }
