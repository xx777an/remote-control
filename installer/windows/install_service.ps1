param(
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
    $gwDir = Join-Path $dataRoot 'android-gateway'
    foreach ($d in @($svcDir, $pkgDir, $gwDir)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }

    Log "install start app=$app payload=$payload"
    foreach ($f in @('RtcSystemService.exe', 'headless_host.py', 'lock_desktop.py', 'service_identity_setup.py', 'install_rtc_service.ps1')) {
        $src = Join-Path $payload ('service-pkg\' + $f)
        if (-not (Test-Path -LiteralPath $src)) { throw "Missing payload file: $src" }
        Copy-Item -Force -LiteralPath $src -Destination (Join-Path $pkgDir $f)
    }
    foreach ($f in @('cert.pem', 'key.pem')) {
        $src = Join-Path $payload ('gateway\' + $f)
        if (-not (Test-Path -LiteralPath $src)) { throw "Missing gateway material: $src" }
        Copy-Item -Force -LiteralPath $src -Destination (Join-Path $gwDir $f)
    }
    foreach ($d in @($pkgDir, $gwDir)) {
        & icacls.exe $d /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    }

    $python = Join-Path $app 'runtime\python.exe'
    $gwArgs = @(
        '-u', '-B', (Join-Path $app 'rtc_android_gateway.py'),
        '--host', '0.0.0.0', '--port', '9460',
        '--cert', (Join-Path $gwDir 'cert.pem'), '--key', (Join-Path $gwDir 'key.pem'),
        '--service-json', (Join-Path $svcDir 'service.json'),
        '--app-root', $app,
        '--log', (Join-Path $svcDir 'android-gateway.log')
    )
    $extra = @{
        name = 'android'
        desktop = 'default'
        exe = $python
        args = $gwArgs
        restart_ms = 3000
        cwd = $app
        log = (Join-Path $svcDir 'android-gateway-stdout.log')
    }
    $extraPath = Join-Path $pkgDir 'client-extra.json'
    [IO.File]::WriteAllText($extraPath, ($extra | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))

    $ps = Join-Path $env:SystemRoot 'WindowsPowerShell\v1.0\powershell.exe'
    $installer = Join-Path $pkgDir 'install_rtc_service.ps1'
    $out = & $ps -NoProfile -ExecutionPolicy Bypass -File $installer -Action install -AppRoot $app -PackageDir $pkgDir -ExtraManagedFile $extraPath 2>&1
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
    $listening = $false
    for ($i = 0; $i -lt 20; $i++) {
        if (Get-NetTCPConnection -State Listen -LocalPort 9460 -ErrorAction SilentlyContinue) { $listening = $true; break }
        Start-Sleep -Milliseconds 500
    }
    Log ("service=Running gateway9460=" + $listening)
    if (-not $listening) { Log 'warning: android gateway not listening on 9460 yet' }

    # Do not leave the shared gateway key inside the Program Files payload.
    $gwPayload = Join-Path $payload 'gateway'
    if (Test-Path -LiteralPath $gwPayload) { Remove-Item -LiteralPath $gwPayload -Recurse -Force }
    Log 'INSTALL_OK'
    exit 0
}
catch {
    Log ('INSTALL_FAILED ' + $_.Exception.Message)
    exit 1
}
