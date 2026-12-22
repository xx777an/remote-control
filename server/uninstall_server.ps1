param(
    [string]$AppRoot = $PSScriptRoot,
    [string]$DataDir = (Join-Path $env:ProgramData 'yuankong-server'),
    [string]$ServiceName = 'yuankong-server',
    [int]$RelayPort = 9450,
    [int]$HttpsPort = 9443,
    [int]$ConfigPort = 9085,
    [switch]$PurgeData
)
$ErrorActionPreference = 'Continue'
$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    & sc.exe delete $ServiceName | Out-Null
}
# Stop leftover python processes belonging to this server installation.
try {
    $needle = (Join-Path $DataDir 'server.json').ToLowerInvariant()
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -and ($_.CommandLine.ToLowerInvariant().Contains($needle) -or $_.CommandLine.ToLowerInvariant().Contains($AppRoot.ToLowerInvariant()))
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
} catch { }
foreach ($proto in @('TCP', 'UDP')) {
    Get-NetFirewallRule -DisplayName "yuankong-server-relay-$RelayPort-$proto" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
}
Get-NetFirewallRule -DisplayName "yuankong-server-config-*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
Get-NetFirewallRule -DisplayName "yuankong-server-https-$HttpsPort-TCP" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
if ($PurgeData -and (Test-Path $DataDir)) {
    Remove-Item -Recurse -Force $DataDir -ErrorAction SilentlyContinue
}
exit 0
