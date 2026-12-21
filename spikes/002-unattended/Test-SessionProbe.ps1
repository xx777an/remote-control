param([ValidateRange(0,120)][int]$ObserveSeconds = 0, [switch]$TestAutomaticStart, [switch]$ArmBootTest)
$ErrorActionPreference = 'Stop'
$name = 'RemoteControlSessionProbe'
$manifest = Join-Path $PSScriptRoot 'boot-test.json'
if ($ArmBootTest -and ($ObserveSeconds -or $TestAutomaticStart -or (Test-Path -LiteralPath $manifest))) { throw 'Conflicting switches or existing boot test manifest' }
if (Get-Service -Name $name -ErrorAction SilentlyContinue) { throw 'Probe service already exists' }
$stage = Join-Path $env:ProgramData ('RemoteControlSessionProbe-' + [Guid]::NewGuid().ToString('N'))
$created = $false
$armed = $false
$null = New-Item -ItemType Directory -Path $stage
function Invoke-Checked([string]$Exe, [string[]]$Argv) {
    $output = & $Exe @Argv
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed ($LASTEXITCODE): $output" }
}
try {
    Invoke-Checked icacls.exe @($stage,'/inheritance:r','/grant:r','*S-1-5-32-544:(OI)(CI)F','*S-1-5-18:(OI)(CI)F','*S-1-5-19:(OI)(CI)RX')
    $bin = Join-Path $stage 'SessionProbe.exe'
    $log = Join-Path $stage 'sessions.txt'
    $null = New-Item -ItemType File -Path $log
    Invoke-Checked icacls.exe @($log,'/grant:r','*S-1-5-19:M')
    $framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
    Invoke-Checked (Join-Path $framework 'csc.exe') @('/nologo','/target:exe',"/out:$bin",'/reference:System.ServiceProcess.dll',(Join-Path $PSScriptRoot 'SessionProbe.cs'))
    Invoke-Checked sc.exe @('create',$name,'binPath=',$bin,'start=','demand','obj=','NT AUTHORITY\LocalService')
    $created = $true
    if ($ArmBootTest) {
        $boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
        Invoke-Checked sc.exe @('config',$name,'start=','auto')
        $svc = Get-CimInstance Win32_Service -Filter "Name='$name'"
        if ($svc.StartMode -ne 'Auto' -or $svc.State -ne 'Stopped' -or $svc.StartName -ne 'NT AUTHORITY\LocalService' -or (Get-Item -LiteralPath $log).Length -ne 0) { throw 'Boot probe is not armed cleanly' }
        @{ PriorBootUtc=$boot.ToString('o'); Stage=$stage } | ConvertTo-Json | Set-Content -LiteralPath $manifest -Encoding ASCII
        $armed = $true
        Write-Output 'ARMED: automatic service is stopped; startup log empty'
        return
    }
    if ($TestAutomaticStart) {
        Invoke-Checked sc.exe @('config',$name,'start=','auto')
        $config = Get-CimInstance Win32_Service -Filter "Name='$name'"
        if ($config.StartMode -ne 'Auto' -or $config.StartName -ne 'NT AUTHORITY\LocalService') {
            throw 'Unexpected startup mode or service identity'
        }
        Write-Output 'PASS: SCM reports automatic startup under LocalService (no reboot)'
    }
    try { Start-Service -Name $name } catch { & sc.exe query $name; throw }
    if ((Get-Service -Name $name).Status -ne 'Running') { throw 'SCM did not report Running' }
    $started = Get-Content -LiteralPath $log
    if ($started -notmatch '^started service-session=0 console-session=[0-9]+$') { throw 'Missing Session 0 startup proof' }
    Write-Output $started
    if ($ObserveSeconds -gt 0) {
        Write-Output "READY: observing lock/unlock for $ObserveSeconds seconds"
        Start-Sleep -Seconds $ObserveSeconds
    }
    Stop-Service -Name $name
    $stopped = Get-Content -LiteralPath $log | Select-Object -Last 1
    if ($stopped -notmatch '^stopped service-session=0 console-session=[0-9]+$') { throw 'Missing stop proof' }
    Write-Output $stopped
    if ($ObserveSeconds -gt 0) {
        $events = Get-Content -LiteralPath $log | Where-Object { $_ -match '^Session(Lock|Unlock) target-session=' }
        Write-Output $events
        $locked = $null
        $matched = $false
        foreach ($event in $events) {
            if ($event -match '^SessionLock target-session=([0-9]+) ') { $locked = $Matches[1] }
            elseif ($event -match '^SessionUnlock target-session=([0-9]+) ' -and $Matches[1] -eq $locked) { $matched = $true; break }
        }
        if (-not $matched) { throw 'No matching lock and unlock recorded' }
        Write-Output 'PASS: same-session lock and unlock observed'
    }
} finally {
    if (-not $armed) {
        if ($created) {
            Stop-Service -Name $name -ErrorAction SilentlyContinue
            Invoke-Checked sc.exe @('delete',$name)
        }
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
if ((Get-Service -Name $name -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath $stage)) { throw 'Cleanup could not be verified' }
Write-Output 'PASS: service and staging directory removed'
