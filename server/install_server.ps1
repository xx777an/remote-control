param(
    [string]$PublicUrl = '',
    [string]$RelayPublic = '',
    [string]$Name = '远控服务端',
    [string]$AccessToken = '',
    [string]$AppRoot = $PSScriptRoot,
    [string]$DataDir = (Join-Path $env:ProgramData 'yuankong-server'),
    [string]$ServiceName = 'yuankong-server',
    [int]$RelayPort = 9450,
    [int]$DirectoryPort = 9082,
    [int]$AccountPort = 9084,
    [int]$ConfigPort = 9085,
    [int]$HttpsPort = 9443,
    [int]$AdminPort = 9096,
    [string]$LanIp = '',
    [string]$PublicIp = '',
    [switch]$SkipNat,
    [switch]$ForceConfig,
    [switch]$SkipService,
    [switch]$SkipFirewall
)
$ErrorActionPreference = 'Stop'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required' }

function Write-Utf8([string]$Path, [string]$Text) {
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

$AppRoot = (Resolve-Path $AppRoot).Path
$python = Join-Path $AppRoot 'runtime\python.exe'
$init = Join-Path $AppRoot 'rtc_server_init.py'
$server = Join-Path $AppRoot 'rtc_server.py'
$svcExe = Join-Path $AppRoot 'RtcSystemService.exe'
foreach ($f in @($python, $init, $server)) { if (-not (Test-Path $f)) { throw "Missing server file: $f" } }
if (-not $SkipService -and -not (Test-Path $svcExe)) { throw "Missing service host: $svcExe" }

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$queueDir = Join-Path $DataDir 'queue'
New-Item -ItemType Directory -Force -Path $queueDir | Out-Null
# Lock data directory to SYSTEM + Administrators (no /T: new files inherit).
& icacls.exe $DataDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Failed to set data directory ACL' }

$serverJson = Join-Path $DataDir 'server.json'
$logPath = Join-Path $DataDir 'install.log'
$log = New-Object System.Collections.Generic.List[string]
$log.Add((Get-Date).ToString('s') + " install start app=$AppRoot data=$DataDir")
if (-not (Test-Path $serverJson) -or $ForceConfig) {
    $detLan = $LanIp
    $detPub = $PublicIp
    $natStatus = 'manual'
    $natKeep = $false
    $netScript = Join-Path $AppRoot 'rtc_server_net.py'
    if ((Test-Path $netScript) -and -not $PublicUrl) {
        $netArgs = @('-B', $netScript, '--https-port', "$HttpsPort", '--config-port', "$ConfigPort",
                     '--relay-port', "$RelayPort", '--json')
        if ($LanIp) { $netArgs += @('--lan-ip', $LanIp) }
        if ($PublicIp) { $netArgs += @('--public-ip', $PublicIp) }
        if (-not $SkipNat) { $netArgs += '--map' }
        try {
            $netOut = & $python @netArgs 2>$null | Out-String
            $netObj = $netOut | ConvertFrom-Json
            if ($netObj.lan_ip) { $detLan = [string]$netObj.lan_ip }
            if ($netObj.public_ip) { $detPub = [string]$netObj.public_ip }
            if ($netObj.nat_status) { $natStatus = [string]$netObj.nat_status }
            if ($netObj.mapped) { $natKeep = $true }
            $log.Add("net detect lan=$detLan public=$detPub nat=$natStatus mapped=$($netObj.mapped)")
        } catch {
            $log.Add('net detect failed: ' + $_.Exception.Message)
        }
    }
    $argsList = @('-B', $init, '--data-dir', $DataDir,
                  '--name', $Name, '--relay-port', "$RelayPort", '--directory-port', "$DirectoryPort",
                  '--account-port', "$AccountPort", '--config-port', "$ConfigPort", '--https-port', "$HttpsPort", '--admin-port', "$AdminPort")
    if ($PublicUrl) {
        $argsList += @('--public-url', $PublicUrl)
    } else {
        if ($detLan) { $argsList += @('--lan-ip', $detLan) }
        if ($detPub) { $argsList += @('--public-ip', $detPub) }
        $argsList += @('--nat-status', $natStatus)
        if ($natKeep) { $argsList += '--upnp-keepalive' }
    }
    if ($RelayPublic) { $argsList += @('--relay-public', $RelayPublic) }
    if ($AccessToken) { $argsList += @('--access-token', $AccessToken) }
    if ($ForceConfig) { $argsList += '--force' }
    $env:RTC_SERVER_ACCESS_TOKEN = $AccessToken
    $out = & $python @argsList 2>&1 | Out-String
    $env:RTC_SERVER_ACCESS_TOKEN = ''
    if ($LASTEXITCODE -ne 0) { $log.Add($out); Write-Utf8 $logPath ($log -join "`r`n"); throw "rtc_server_init failed: $out" }
    $log.Add('server config initialized')
} else {
    $log.Add('existing server.json preserved')
}

$managedPath = Join-Path $DataDir 'managed.json'
$managed = @{
    stop_flag = (Join-Path $DataDir 'stop.flag')
    processes = @(
        @{
            name = 'server'
            desktop = 'default'
            exe = $python
            args = @('-u', '-B', $server, '--config', $serverJson, '--app-root', $AppRoot)
            cwd = $AppRoot
            restart_ms = 3000
            log = (Join-Path $DataDir 'server-stdout.log')
        }
    )
}
Write-Utf8 $managedPath ($managed | ConvertTo-Json -Depth 6)

if (-not $SkipFirewall) {
    foreach ($proto in @('TCP', 'UDP')) {
        $fwName = "yuankong-server-relay-$RelayPort-$proto"
        Get-NetFirewallRule -DisplayName $fwName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        New-NetFirewallRule -DisplayName $fwName -Direction Inbound -Action Allow -Protocol $proto -LocalPort $RelayPort -Profile Any | Out-Null
    }
    $cfgFwName = "yuankong-server-config-$ConfigPort-TCP"
    Get-NetFirewallRule -DisplayName $cfgFwName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $cfgFwName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $ConfigPort -RemoteAddress LocalSubnet -Profile Any | Out-Null
    $httpsFwName = "yuankong-server-https-$HttpsPort-TCP"
    Get-NetFirewallRule -DisplayName $httpsFwName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName $httpsFwName -Direction Inbound -Action Allow -Protocol TCP -LocalPort $HttpsPort -Profile Any | Out-Null
    $log.Add("firewall relay port $RelayPort opened TCP+UDP; config port $ConfigPort allowed from local subnet; https port $HttpsPort opened")
}

if (-not $SkipService) {
    $binPath = '"' + $svcExe + '" --queue "' + $queueDir + '" --managed "' + $managedPath + '" --service-name "' + $ServiceName + '"'
    $existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }
        & sc.exe delete $ServiceName | Out-Null
        Start-Sleep -Seconds 1
    }
    New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName '远控服务端' -StartupType Automatic -Description 'yuankong server (directory, relay, account)' | Out-Null
    Start-Service -Name $ServiceName
    Start-Sleep -Seconds 4
    $svc = Get-Service -Name $ServiceName
    if ($svc.Status -ne 'Running') { Write-Utf8 $logPath ($log -join "`r`n"); throw 'yuankong-server service failed to start' }
    $log.Add("service $ServiceName running")
}

$ok = $false
for ($i = 0; $i -lt 20; $i++) {
    try {
        $req = [System.Net.WebRequest]::Create("http://127.0.0.1:$ConfigPort/rtc-config/health")
        $req.Proxy = $null
        $req.Timeout = 1500
        $resp = $req.GetResponse()
        $reader = New-Object System.IO.StreamReader($resp.GetResponseStream())
        $body = $reader.ReadToEnd()
        $reader.Close(); $resp.Close()
        if ($body -match '"ok"\s*:\s*true') { $ok = $true; break }
    } catch { Start-Sleep -Milliseconds 800 }
}
$log.Add("config endpoint health ok=$ok port=$ConfigPort")
if ($ok) {
    $show = Join-Path $AppRoot 'show_access_token.py'
    if (Test-Path $show) {
        try { & $python $show $serverJson '--write-out' $DataDir | Out-Null } catch { }
    }
}
Write-Utf8 $logPath ($log -join "`r`n")
if (-not $ok) { throw "Server config endpoint did not become ready on port $ConfigPort; see $logPath" }
$summary = ''
try {
    $cfgNow = Get-Content -Raw -Encoding UTF8 $serverJson | ConvertFrom-Json
    $summary = " lan=$($cfgNow.lan_url) public=$($cfgNow.public_url) https=$HttpsPort nat=$($cfgNow.nat_status)"
} catch { }
Write-Output "SERVER_INSTALL_OK url=$PublicUrl data=$DataDir service=$ServiceName$summary info=connect-info.txt"
