$ErrorActionPreference = 'Stop'
if ($env:COMPUTERNAME -ieq 'xj-f' -or $PSScriptRoot -ine 'C:\RemoteControlLab') { throw 'Guest only' }
'BOOT_UTC=' + (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')
$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
$policy = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
foreach ($item in @(@{Path=$winlogon;Name='AutoAdminLogon'},@{Path=$policy;Name='DisableAutomaticRestartSignOn'},@{Path=$policy;Name='AutomaticRestartSignOnConfig'})) {
    $key = Get-Item -LiteralPath $item.Path
    $value = $key.GetValue($item.Name,$null)
    if ($null -eq $value) { $value = 'not_configured' }
    $item.Name + '=' + $value
}
$target = Get-LocalUser -Name 'RemoteLab'
$xpath = "*[System[EventID=4624]] and *[EventData[Data[@Name='TargetUserSid']='$($target.SID.Value)']] and *[EventData[Data[@Name='LogonType']='2' or Data[@Name='LogonType']='10' or Data[@Name='LogonType']='11']]"
$login = Get-WinEvent -LogName Security -FilterXPath $xpath -MaxEvents 1 -ErrorAction SilentlyContinue -ErrorVariable errors
if (@($errors | Where-Object FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*').Count) { throw 'Cannot query Security log' }
'REMOTELAB_INTERACTIVE_AUDIT_SAMPLE=' + [bool]$login
& "$env:SystemRoot\System32\auditpol.exe" /get '/subcategory:{0CCE9215-69AE-11D9-BED3-505054503030}'
if ($LASTEXITCODE -ne 0) { throw 'Cannot query Audit Logon' }
$receipt = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'Receipts') -Filter 'Observe-*.log' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($receipt) { 'LOCK_RECEIPT=' + (Get-Content -LiteralPath $receipt.FullName -Tail 1) }
'BOOT_PREFLIGHT_READ_COMPLETE'
