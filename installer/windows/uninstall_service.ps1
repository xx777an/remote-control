param(
    [Parameter(Mandatory = $true)][string]$AppDir
)

$ErrorActionPreference = 'Continue'
$app = [IO.Path]::GetFullPath($AppDir).TrimEnd([char]92)
$dataRoot = Join-Path $env:ProgramData 'HermesRtc'
$pkgDir = Join-Path $dataRoot 'service-pkg'

# Stop the panel/exe if it was started from this install directory.
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.StartsWith($app, [StringComparison]::OrdinalIgnoreCase)
} | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch { }
}

$installer = Join-Path $pkgDir 'install_rtc_service.ps1'
$svc = Get-CimInstance Win32_Service -Filter "Name='HermesRtcSystemService'" -ErrorAction SilentlyContinue
$svcBelongsHere = $svc -and $svc.PathName -and $svc.PathName.ToLowerInvariant().Contains($app.ToLowerInvariant())
if ($svcBelongsHere -and (Test-Path -LiteralPath $installer)) {
    & (Join-Path $env:SystemRoot 'WindowsPowerShell\v1.0\powershell.exe') -NoProfile -ExecutionPolicy Bypass -File $installer -Action uninstall -AppRoot $app -PackageDir $pkgDir | Out-Null
}

# Remove firewall rules created for this install path.
$sha = [Security.Cryptography.SHA256]::Create()
$hash = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($app.ToLowerInvariant()))
$tag = 'HermesRemoteClient-' + ([BitConverter]::ToString($hash)).Replace('-', '').Substring(0, 12)
Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.Name -like ($tag + '-*') } | ForEach-Object {
    try { Remove-NetFirewallRule -Name $_.Name -ErrorAction SilentlyContinue } catch { }
}

# Remove only the per-user autostart value if it points at this install.
try {
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $value = (Get-ItemProperty -LiteralPath $runKey -Name 'RemoteClientLanTrial' -ErrorAction SilentlyContinue).RemoteClientLanTrial
    if ($value -and $value.ToLowerInvariant().Contains($app.ToLowerInvariant())) {
        Remove-ItemProperty -LiteralPath $runKey -Name 'RemoteClientLanTrial' -ErrorAction SilentlyContinue
    }
} catch { }

exit 0
