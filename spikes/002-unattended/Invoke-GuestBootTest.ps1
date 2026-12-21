param([switch]$Read)
$ErrorActionPreference = 'Stop'
if ($env:COMPUTERNAME -ieq 'xj-f' -or $PSScriptRoot -ine 'C:\RemoteControlLab') { throw 'Guest only' }
if (-not $Read) {
    & (Join-Path $PSScriptRoot 'Test-SessionProbe.ps1') -ArmBootTest
    return
}
$manifest = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'boot-test.json') | ConvertFrom-Json
$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
$prior = [datetimeoffset]::Parse([string]$manifest.PriorBootUtc).UtcDateTime
if ($boot -le $prior) { throw 'No new guest boot; probe not read or removed' }
$reader = Join-Path $PSScriptRoot 'Read-BootTest.ps1'
$data = & $reader | ConvertFrom-Json
$target = Get-LocalUser -Name 'RemoteLab'
$stamp = $boot.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
$xpath = "*[System[EventID=4624 and TimeCreated[@SystemTime >= '$stamp']]] and *[EventData[Data[@Name='TargetUserSid']='$($target.SID.Value)']] and *[EventData[Data[@Name='LogonType']='2' or Data[@Name='LogonType']='10' or Data[@Name='LogonType']='11' or Data[@Name='LogonType']='12']]"
$login = Get-WinEvent -LogName Security -FilterXPath $xpath -Oldest -MaxEvents 1 -ErrorAction SilentlyContinue -ErrorVariable errors
if (@($errors | Where-Object FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*').Count) { throw 'Cannot query target logon audit' }
$loginUtc = if ($login) { $login.TimeCreated.ToUniversalTime().ToString('o') }
$startedBefore = $false
if ($loginUtc -and $data.ProbeProcessUtc) {
    $procUtc = [datetimeoffset]::Parse([string]$data.ProbeProcessUtc).UtcDateTime
    $startedBefore = ($procUtc -ge $boot -and $procUtc -lt $login.TimeCreated.ToUniversalTime())
}
$lines = @('BOOT_UTC=' + $data.BootUtc; 'PROBE_STARTED_UTC=' + $data.ProbeProcessUtc; 'FIRST_REMOTELAB_LOGON_UTC=' + $loginUtc; 'PROBE_SESSION=' + $data.ProbeProcessSession; 'SERVICE_STATE=' + $data.ServiceState; 'START_MODE=' + $data.StartMode; 'FIRST_PROBE_LINE=' + $data.FirstProbeLine)
$pass = $startedBefore -and $data.ProbeProcessSession -eq 0 -and $data.ServiceState -eq 'Running' -and $data.StartMode -eq 'Auto' -and $data.FirstProbeLine -match '^started service-session=0 console-session=[0-9]+$'
$result = if ($pass) {'RESULT SERVICE_STARTED_BEFORE_REMOTELAB_LOGON'} else {'RESULT STARTUP_ORDER_NOT_VERIFIED'}
$dir = Join-Path $PSScriptRoot 'Receipts'
$null = New-Item -ItemType Directory -Path $dir -Force
$file = Join-Path $dir ('Boot-' + [guid]::NewGuid().ToString('N') + '.log')
$lines | Set-Content -LiteralPath $file -Encoding ASCII
$lines
$cleanup = @(& $reader -Cleanup)
$cleanup | Add-Content -LiteralPath $file -Encoding ASCII
$cleanup
$result | Add-Content -LiteralPath $file -Encoding ASCII
$result
