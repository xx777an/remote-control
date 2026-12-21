$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA ('RemoteControlLab-ReceiptTest-' + [guid]::NewGuid().ToString('N'))
$runner = Join-Path $PSScriptRoot 'Invoke-GuestObserve.ps1'
try {
    foreach ($shouldFail in @($false,$true)) {
        $case = Join-Path $root ([string]$shouldFail)
        $rows = @(& $runner -ReceiptDirectory $case -SelfTest -SimulateFailure:$shouldFail)
        $files = @(Get-ChildItem -LiteralPath $case -Filter 'Observe-*.log' -File)
        if ($files.Count -ne 1) { throw 'Expected exactly one receipt' }
        $text = @(Get-Content -LiteralPath $files[0].FullName)
        if ($text[0] -notmatch '^RUN [0-9a-f]{32} BOOT_UTC=' -or $text[1] -ne 'SELFTEST_MARKER') { throw 'Missing run identity or marker' }
        $expected = if ($shouldFail) {'RESULT SELFTEST_FAILED'} else {'RESULT SELFTEST_PASSED'}
        if ($text[-1] -ne $expected -or $rows[-1] -ne $expected) { throw 'Terminal receipt missing' }
    }
    'RECEIPT_TEST_PASS'
} finally {
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
