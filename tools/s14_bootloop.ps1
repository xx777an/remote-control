# S1.4 reboot loop (runs at every boot as SYSTEM).
# Verifies display devices with s14_check.py --pnp-only, then reboots again
# until the target number of boots is reached. Any device problem stops the
# loop and leaves state/s14_bootloop.STOP behind for review.
param(
    [switch]$NoReboot,
    [int]$Target = 0
)

$root = 'C:\hermes\projects\remote-control'
$stateFile = Join-Path $root 'state\s14_bootloop.json'
$stopFile = Join-Path $root 'state\s14_bootloop.STOP'
$outFile = Join-Path $root 'state\s14_bootloop.out'
$python = $null
$cand = Get-ChildItem 'C:\Users\Administrator\AppData\Local\hermes\tools\python-3.14*\python.exe' -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
if ($cand) { $python = $cand.FullName }
if (-not $python) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $python = $cmd.Source }
}

function Log([string]$text) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $text
    Add-Content -Path $outFile -Value $line -Encoding UTF8
}

if (-not $python) { Log 'no python found'; exit 2 }

if (Test-Path $stopFile) { Log 'STOP marker present, nothing to do'; exit 0 }

$state = @{ count = 0; target = 5 }
if (Test-Path $stateFile) {
    $loaded = Get-Content $stateFile -Raw | ConvertFrom-Json
    $state.count = [int]$loaded.count
    $state.target = [int]$loaded.target
}
if ($Target -gt 0) { $state.target = $Target }
$state.count = $state.count + 1

$label = 'boot{0}' -f $state.count
Log ('--- {0} start (target {1})' -f $label, $state.target)

$checkOut = & $python (Join-Path $root 'tools\s14_check.py') --pnp-only --label $label 2>&1
$code = $LASTEXITCODE
Log ($checkOut -join "`n")
Log ('check exit={0}' -f $code)

$state | ConvertTo-Json | Set-Content -Path $stateFile -Encoding UTF8

if ($code -ne 0) {
    'device problem, loop stopped' | Set-Content -Path $stopFile -Encoding UTF8
    Log 'device problem -> STOP (no reboot)'
    exit 1
}

if ($state.count -ge $state.target) {
    Log 'target reached -> no more reboots'
    exit 0
}

if ($NoReboot) { Log 'NoReboot set -> skip shutdown'; exit 0 }

Log ('rebooting in 20s (boot {0} of {1})' -f ($state.count + 1), $state.target)
& shutdown.exe /r /t 20 /c "S1.4 reboot loop" /d p:2:4
exit 0
