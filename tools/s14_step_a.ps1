$ErrorActionPreference = 'Continue'
$backup = 'C:\hermes\backup\intel-display-32.0.101.7088'
New-Item -ItemType Directory -Force -Path $backup | Out-Null
Write-Output "STEP1 export driver package"
$out = pnputil /export-driver oem15.inf $backup 2>&1
Write-Output ("  export_rc=" + $LASTEXITCODE)
$inf = Get-ChildItem -Path $backup -Recurse -Filter '*.inf' -ErrorAction SilentlyContinue
Write-Output ("  exported_inf_count=" + @($inf).Count + " path=" + (($inf | Select-Object -First 3 | ForEach-Object { $_.FullName }) -join ';'))

$instance = 'PCI\VEN_8086&DEV_46D0&SUBSYS_72708086&REV_00\3&11583659&0&10'
Write-Output "STEP2 remove device node"
$out = pnputil /remove-device $instance 2>&1
Write-Output ("  remove_rc=" + $LASTEXITCODE)
Start-Sleep -Seconds 3
Write-Output "STEP3 rescan hardware"
$out = pnputil /scan-devices 2>&1
Write-Output ("  scan_rc=" + $LASTEXITCODE)
Start-Sleep -Seconds 8

$d = Get-PnpDevice -InstanceId $instance -ErrorAction SilentlyContinue
if ($d) {
  $ver = (Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_DriverVersion -ErrorAction SilentlyContinue).Data
  $code = (Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_ProblemCode -ErrorAction SilentlyContinue).Data
  Write-Output ("  after: status=" + $d.Status + " problem=" + $code + " version=" + $ver)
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
