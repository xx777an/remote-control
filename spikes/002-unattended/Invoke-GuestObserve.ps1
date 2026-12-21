param(
    [string]$ReceiptDirectory = (Join-Path $PSScriptRoot 'Receipts'),
    [switch]$SelfTest,
    [switch]$SimulateFailure
)
$ErrorActionPreference = 'Stop'
$probe = Join-Path $PSScriptRoot 'Test-LockObserve.ps1'
if (-not $SelfTest) {
    if ($SimulateFailure -or $env:COMPUTERNAME -ieq 'xj-f' -or $PSScriptRoot -ine 'C:\RemoteControlLab' -or -not (Test-Path -LiteralPath $probe -PathType Leaf)) { throw 'Not the isolated guest probe directory' }
}
$null = New-Item -Path $ReceiptDirectory -ItemType Directory -Force
$run = [guid]::NewGuid().ToString('N')
$receipt = Join-Path $ReceiptDirectory ('Observe-' + $run + '.log')
$boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')
function Publish([string]$Line) {
    Add-Content -LiteralPath $receipt -Encoding ASCII -Value $Line
    Write-Output $Line
}
Publish ('RUN ' + $run + ' BOOT_UTC=' + $boot)
$tag = if ($SelfTest) {'SELFTEST'} else {'OBSERVE'}
try {
    if ($SelfTest) {
        Publish 'SELFTEST_MARKER'
        if ($SimulateFailure) { throw 'Self-test failure' }
    } else {
        & $probe -ObserveSeconds 480 | ForEach-Object { Publish ([string]$_) }
    }
    Publish ('RESULT ' + $tag + '_PASSED')
} catch {
    Publish ('ERROR ' + $_.Exception.Message)
    Publish ('RESULT ' + $tag + '_FAILED')
    if (-not $SelfTest) { exit 1 }
}
