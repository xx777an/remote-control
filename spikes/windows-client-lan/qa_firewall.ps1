param([string]$AppDir, [string]$Rule)
$ProgressPreference = 'SilentlyContinue'
$AppDir = $AppDir.Replace('/', [char]92)
foreach ($suffix in '', '-broker') {
    $name = $Rule + $suffix
    Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
}
$targets = @(
    @{ Name = $Rule; Program = (Join-Path $AppDir 'runtime\python.exe') },
    @{ Name = "$Rule-broker"; Program = (Join-Path $AppDir 'rtc-lan-auth9.exe') }
)
foreach ($t in $targets) {
    if (-not (Test-Path -LiteralPath $t.Program)) { throw ('missing ' + $t.Program) }
    New-NetFirewallRule -Name $t.Name -DisplayName $t.Name -Enabled True -Direction Inbound -Action Allow `
        -Program $t.Program -Profile Any | Out-Null
}
$removed = 0
Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object {
    $a = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    if ($a -and $a.Program -and ($a.Program -match 'hermesrtctrial|RemoteClientLanTrial')) {
        $_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        $script:removed++
    }
}
"FW_READY removed_blocks=$removed"
