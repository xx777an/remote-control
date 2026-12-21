$v = Get-PnpDevice -InstanceId 'ROOT\DISPLAY\0003'
$c = (Get-PnpDeviceProperty -InstanceId 'ROOT\DISPLAY\0003' -KeyName DEVPKEY_Device_ProblemCode).Data
Write-Output ("vdd_status=" + $v.Status + " problem=" + $c)
