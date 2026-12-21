$ErrorActionPreference = 'Continue'
$backup = 'C:\hermes\backup\intel-display-32.0.101.7088'
$instance = 'PCI\VEN_8086&DEV_46D0&SUBSYS_72708086&REV_00\3&11583659&0&10'

Write-Output "STEP1 delete driver package oem15.inf (uninstall + force)"
$out = pnputil /delete-driver oem15.inf /uninstall /force 2>&1
Write-Output ("  delete_rc=" + $LASTEXITCODE)
Start-Sleep -Seconds 5
$left = pnputil /enum-drivers 2>&1 | Select-String -SimpleMatch 'iigd_dch.inf'
Write-Output ("  still_in_store=" + [bool]$left)

Write-Output "STEP2 re-add from exported backup"
$out = pnputil /add-driver "$backup\iigd_dch.inf" /install 2>&1
Write-Output ("  add_rc=" + $LASTEXITCODE)
Start-Sleep -Seconds 3
$out = pnputil /scan-devices 2>&1
Write-Output ("  scan_rc=" + $LASTEXITCODE)
Start-Sleep -Seconds 10

$d = Get-PnpDevice -InstanceId $instance -ErrorAction SilentlyContinue
if ($d) {
  $ver = (Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_DriverVersion -ErrorAction SilentlyContinue).Data
  $code = (Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_ProblemCode -ErrorAction SilentlyContinue).Data
  $infp = (Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_DriverInfPath -ErrorAction SilentlyContinue).Data
  Write-Output ("  after: status=" + $d.Status + " problem=" + $code + " version=" + $ver + " inf=" + $infp)
} else {
  Write-Output "  after: DEVICE MISSING"
}
Add-Type -AssemblyName System.Windows.Forms
$s = [System.Windows.Forms.Screen]::PrimaryScreen
Write-Output ("  screen=" + $s.Bounds.Width + "x" + $s.Bounds.Height)
$vdd = Get-PnpDevice -InstanceId 'ROOT\DISPLAY\0003' -ErrorAction SilentlyContinue
if ($vdd) {
  $vcode = (Get-PnpDeviceProperty -InstanceId 'ROOT\DISPLAY\0003' -KeyName DEVPKEY_Device_ProblemCode -ErrorAction SilentlyContinue).Data
  Write-Output ("  vdd_status=" + $vdd.Status + " problem=" + $vcode)
}
