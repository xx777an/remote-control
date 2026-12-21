﻿param(
    [Parameter(Mandatory = $true)][string]$AppRoot,
    [Parameter(Mandatory = $true)][string]$PayloadDir
)

$ErrorActionPreference = 'Stop'
$dataRoot = Join-Path $env:ProgramData 'HermesRtc'
$logDir = $dataRoot
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
$log = Join-Path $logDir 'install.log'

function Log([string]$message) {
    $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $message
    try { Add-Content -LiteralPath $log -Value $line -Encoding UTF8 } catch { }
}

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Administrator privileges required'
    }
}

try {
    Assert-Admin
    $app = [IO.Path]::GetFullPath($AppRoot).TrimEnd([char]92)
    $payload = [IO.Path]::GetFullPath($PayloadDir).TrimEnd([char]92)
    if (-not (Test-Path -LiteralPath (Join-Path $app 'runtime\python.exe'))) {
        throw "App runtime missing: $app"
    }
    $svcDir = Join-Path $dataRoot 'service'
    $pkgDir = Join-Path $dataRoot 'service-pkg'
    foreach ($d in @($svcDir, $pkgDir)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }

    Log "install start app=$app payload=$payload"
    foreach ($f in @('RtcSystemService.exe', 'headless_host.py', 'lock_desktop.py', 'service_identity_setup.py', 'install_rtc_service.ps1')) {
        $src = Join-Path $payload ('service-pkg\' + $f)
        if (-not (Test-Path -LiteralPath $src)) { throw "Missing payload file: $src" }
        Copy-Item -Force -LiteralPath $src -Destination (Join-Path $pkgDir $f)
    }
    foreach ($d in @($pkgDir)) {
        & icacls.exe $d /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    }

    # Android gateway TLS material is not bundled. It is provisioned per custom
    # server from the authenticated /rtc-config endpoint when the user saves a
    # server profile in the client settings.
    $ps = Join-Path $env:SystemRoot 'WindowsPowerShell\v1.0\powershell.exe'
    $installer = Join-Path $pkgDir 'install_rtc_service.ps1'
    $out = & $ps -NoProfile -ExecutionPolicy Bypass -File $installer -Action install -AppRoot $app -PackageDir $pkgDir 2>&1
    foreach ($line in @($out)) { Log ('[service] ' + [string]$line) }
    if ($LASTEXITCODE -ne 0) { throw "install_rtc_service failed with exit code $LASTEXITCODE" }

    $fw = Join-Path $app 'firewall_setup.ps1'
    if (Test-Path -LiteralPath $fw) {
        $out = & $ps -NoProfile -ExecutionPolicy Bypass -File $fw -AppDir $app -Quiet 2>&1
        foreach ($line in @($out)) { Log ('[firewall] ' + [string]$line) }
        if ($LASTEXITCODE -ne 0) { throw "firewall setup failed with exit code $LASTEXITCODE" }
    } else {
        throw 'firewall_setup.ps1 missing'
    }

    Start-Sleep -Seconds 2
    $svc = Get-Service -Name 'HermesRtcSystemService' -ErrorAction SilentlyContinue
    if (-not $svc -or $svc.Status -ne 'Running') { throw 'HermesRtcSystemService is not Running' }
    Log 'service=Running; Android gateway will start after a custom server is configured'
    Log 'INSTALL_OK'
    exit 0
}
catch {
    Log ('INSTALL_FAILED ' + $_.Exception.Message)
    exit 1
}
