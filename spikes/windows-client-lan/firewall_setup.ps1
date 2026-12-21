<#
  Adds the inbound firewall rules this client needs to be controlled.
  Must run elevated. Idempotent: safe to run on every start.

  Why: the controlled side listens on a random TCP port (broker + backend).
  Windows drops it unless an inbound rule matches, and its own "allow access"
  prompt silently creates a BLOCK rule when nobody answers - which then beats
  any allow rule for that exact path.
#>
param([string]$AppDir, [switch]$Quiet)

$ErrorActionPreference = 'Stop'
$AppDir = $AppDir.Replace('/', [char]92).TrimEnd([char]92)
$digest = [Security.Cryptography.SHA256]::Create()
$key = [BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($AppDir.ToLowerInvariant()))).Replace('-', '').Substring(0, 12)
$tag = 'HermesRemoteClient-' + $key

$programs = @(
    (Join-Path $AppDir 'runtime\python.exe'),
    (Join-Path $AppDir 'rtc-lan-auth9.exe'),
    (Join-Path $AppDir 'RemoteClientLanTrial.exe')
) | Where-Object { Test-Path -LiteralPath $_ }

if (-not $programs) { throw ('no client binaries under ' + $AppDir) }

foreach ($program in $programs) {
    foreach ($protocol in 'TCP', 'UDP') {
        $name = $tag + '-' + [IO.Path]::GetFileNameWithoutExtension($program) + '-' + $protocol
        Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
        New-NetFirewallRule -Name $name -DisplayName $name -Enabled True -Direction Inbound -Action Allow `
            -Program $program -Protocol $protocol -Profile Any | Out-Null
    }
}

# Windows writes per-path Block rules when its own prompt is dismissed; Block wins over Allow.
$removed = 0
Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object {
    $filter = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    if ($filter -and $filter.Program -and ($filter.Program.StartsWith($AppDir, 'OrdinalIgnoreCase'))) {
        $_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        $script:removed++
    }
}

Set-Content -LiteralPath (Join-Path $AppDir 'firewall.ok') -Value $tag -Encoding ASCII
$message = "FIREWALL_READY tag=$tag programs=$($programs.Count) removed_blocks=$removed"
if (-not $Quiet) { $message } else { $message | Out-File -FilePath (Join-Path $AppDir 'firewall.log') -Encoding UTF8 }
