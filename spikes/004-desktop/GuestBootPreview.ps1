param([ValidateSet('Arm','Run','Read')][string]$Mode='Arm')
$ErrorActionPreference='Stop'
$task='RemoteControlLab-PreloginOnce'
$stage=Join-Path $env:ProgramData $task
$inbox='C:\RemoteControlLab\PreloginOnce'
if($env:COMPUTERNAME -ieq 'xj-f' -or (Get-CimInstance Win32_ComputerSystem).Model -ne 'Virtual Machine'){throw 'Isolated guest only'}
if(-not ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'Administrator required'}
$boot=(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
$exe=Join-Path $stage 'BootPreview.exe'
if($Mode -eq 'Run'){
    if($PSScriptRoot -ne $stage -or -not [Security.Principal.WindowsIdentity]::GetCurrent().IsSystem){throw 'Wrong startup context'}
    $prior=[DateTimeOffset]::Parse((Get-Content -LiteralPath (Join-Path $stage 'prior.txt') -Raw).Trim()).UtcDateTime
    $permit=Join-Path $stage 'armed.txt'
    if($boot -le $prior -or -not (Test-Path -LiteralPath $permit)){exit 4}
    $log=Join-Path $stage 'receipt.txt'
    try {
        $p=Start-Process -FilePath $exe -ArgumentList 'broker-prelogin' -PassThru
        if(-not $p.WaitForExit(45000)){throw 'Broker did not exit'}
        @('BOOT_UTC='+$boot.ToString('o');'TASK_RESULT='+$p.ExitCode)|Set-Content -LiteralPath $log -Encoding ASCII
        exit $p.ExitCode
    } finally {if(Test-Path -LiteralPath $permit){Remove-Item -LiteralPath $permit}}
}
if($PSScriptRoot -ne $inbox){throw 'Wrong guest inbox'}
if($Mode -eq 'Read'){
    $entry=Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    if($entry -and ($entry.State -eq 'Running' -or $entry.Actions.Count -ne 1 -or $entry.Actions[0].Arguments -notlike ('*'+$stage+'*'))){throw 'Probe still running or task does not match'}
    foreach($name in 'receipt.txt','probe.log'){
        $file=Join-Path $stage $name
        if(Test-Path -LiteralPath $file){Get-Content -LiteralPath $file}
    }
    $sid=(Get-LocalUser -Name 'RemoteLab').SID.Value
    $stamp=$boot.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    $xpath="*[System[EventID=4624 and TimeCreated[@SystemTime >= '$stamp']]] and *[EventData[Data[@Name='TargetUserSid']='$sid']] and *[EventData[Data[@Name='LogonType']='2' or Data[@Name='LogonType']='10' or Data[@Name='LogonType']='11' or Data[@Name='LogonType']='12']]"
    try {
        $login=Get-WinEvent -LogName Security -FilterXPath $xpath -Oldest -MaxEvents 1 -ErrorAction Stop
        'FIRST_REMOTELAB_LOGON_UTC='+$login.TimeCreated.ToUniversalTime().ToString('o')
    } catch {if($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*'){'LOGON_AUDIT_READ_FAILED'}else{'NO_MATCHING_LOGON'}}
    if($entry){Unregister-ScheduledTask -TaskName $task -Confirm:$false}
    if(Test-Path -LiteralPath $stage){Remove-Item -LiteralPath $stage -Recurse -Force}
    if((Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath $stage)){throw 'Cleanup failed'}
    'CLEAN_PRELOGIN_PROBE'
    return
}
if((Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath $stage)){throw 'Prior probe exists; read/clean first'}
$acl=New-Object Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true,$false)
foreach($id in 'S-1-5-18','S-1-5-32-544'){
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier($id)),'FullControl','ContainerInherit,ObjectInherit','None','Allow')))
}
[IO.Directory]::CreateDirectory($stage,$acl)|Out-Null
$registered=$false
try {
    $pair=Get-Content -LiteralPath (Join-Path $inbox 'pair.txt')
    if($pair.Count -ne 2 -or [guid]::Parse($pair[0]) -eq [guid]::Empty -or [Convert]::FromBase64String($pair[1]).Length -ne 32){throw 'Invalid pairing'}
    $expiry=(Get-Date).AddMinutes(13)
    @($pair[0];$pair[1];$expiry.ToUniversalTime().ToString('o'))|Set-Content -LiteralPath (Join-Path $stage 'armed.txt') -Encoding ASCII
    Copy-Item -LiteralPath (Join-Path $inbox 'BootPreview.exe') -Destination $exe
    Copy-Item -LiteralPath $PSCommandPath -Destination (Join-Path $stage 'GuestBootPreview.ps1')
    $boot.ToString('o')|Set-Content -LiteralPath (Join-Path $stage 'prior.txt') -Encoding ASCII
    $t=New-ScheduledTaskTrigger -AtStartup
    $t.EndBoundary=$expiry.ToString('yyyy-MM-ddTHH:mm:sszzz')
    $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 60) -MultipleInstances IgnoreNew -DeleteExpiredTaskAfter (New-TimeSpan -Minutes 1) -Hidden
    $a=New-ScheduledTaskAction -Execute (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$stage+'\GuestBootPreview.ps1" -Mode Run')
    Register-ScheduledTask -TaskName $task -Action $a -Trigger $t -Settings $settings -User 'SYSTEM' -RunLevel Highest|Out-Null
    $registered=$true
    if((Get-ScheduledTask -TaskName $task).State -ne 'Ready'){throw 'Boot task not ready'}
    Remove-Item -LiteralPath (Join-Path $inbox 'pair.txt')
    'PRELOGIN_ARMED_UNTIL_UTC='+$expiry.ToUniversalTime().ToString('o')
} catch {
    if($registered){Unregister-ScheduledTask -TaskName $task -Confirm:$false}
    Remove-Item -LiteralPath $stage -Recurse -Force
    throw
}
