param([switch]$Cleanup)
$ErrorActionPreference = 'Stop'
$name = 'RemoteControlSessionProbe'
$manifest = Join-Path $PSScriptRoot 'boot-test.json'
$m = Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
$prefix = Join-Path $env:ProgramData 'RemoteControlSessionProbe-'
$stage = [string]$m.Stage
if ($stage -notmatch ('^' + [regex]::Escape($prefix) + '[a-f0-9]{32}$')) { throw 'Invalid probe path' }
$bin = Join-Path $stage 'SessionProbe.exe'
$svc = Get-CimInstance Win32_Service -Filter "Name='$name'"
if ($svc -and ($svc.PathName.Trim('"') -ne $bin -or $svc.StartName -ne 'NT AUTHORITY\LocalService')) { throw 'Existing service does not match probe' }
if ($Cleanup) {
    if ($svc) {
        Stop-Service $name
        & sc.exe delete $name
        if ($LASTEXITCODE -ne 0 -or (Get-Service $name -ErrorAction SilentlyContinue)) { throw 'Service deletion not verified' }
    }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    Remove-Item -LiteralPath $manifest
    if ((Test-Path -LiteralPath $stage) -or (Test-Path -LiteralPath $manifest)) { throw 'Cleanup not verified' }
    'PASS: probe removed'
    return
}
$prior = [datetimeoffset]::Parse([string]$m.PriorBootUtc).UtcDateTime
$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
$line = Get-Content -LiteralPath (Join-Path $stage 'sessions.txt') -TotalCount 1
if ($null -ne $line) { $line = $line.ToString() }
$proc = if ($svc.State -eq 'Running') { Get-Process -Id $svc.ProcessId }
$sessionOutput = & quser.exe 2>$null
$sessionExit = $LASTEXITCODE
$stamp = $boot.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
$xpath = "*[System[EventID=4624 and TimeCreated[@SystemTime >= '$stamp']]] and *[EventData[Data[@Name='LogonType']='2' or Data[@Name='LogonType']='10' or Data[@Name='LogonType']='11']]"
$login = Get-WinEvent -LogName Security -FilterXPath $xpath -Oldest -MaxEvents 1 -ErrorAction SilentlyContinue -ErrorVariable queryError
$loginUtc = if ($login) { $login.TimeCreated.ToUniversalTime().ToString('o') }
$readErrors = @($queryError | Where-Object {$_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*'}).Count
[ordered]@{PriorBootUtc=$prior.ToString('o'); BootUtc=$boot.ToString('o'); NewBoot=($boot -gt $prior); ServiceState=$svc.State; StartMode=$svc.StartMode; FirstProbeLine=$line; ProbeProcessUtc=$(if ($proc) {$proc.StartTime.ToUniversalTime().ToString('o')}); ProbeProcessSession=$(if ($proc) {$proc.SessionId}); QuserExit=$sessionExit; ConsoleSessionListed=[bool]($sessionOutput -match '\bconsole\b'); FirstInteractiveLogonUtc=$loginUtc; AuditReadErrors=$readErrors} | ConvertTo-Json -Compress
