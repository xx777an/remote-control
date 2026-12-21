param($Root, $Python, $Port, $Controller, $Source, $Fixture)
$ErrorActionPreference = 'Stop'
$task = Split-Path $Root -Leaf
$rootWin = (Get-Item -LiteralPath $Root).FullName
$worker = Join-Path $rootWin 'worker.ps1'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
@"
`$ErrorActionPreference = 'Continue'
try {
    & '$Python' -X utf8 -B '$rootWin/check_rtc_reverse_lan.py' --worker '$rootWin' '$Port' '$Controller' '$Source' '$Fixture' *> '$rootWin/worker.log'
    `$code = `$LASTEXITCODE
} catch {
    `$_ | Out-String | Add-Content -LiteralPath '$rootWin/worker.log'
    `$code = 1
}
Set-Content -LiteralPath '$rootWin/result.txt' -Value `$code -Encoding Ascii
"@ | Set-Content -LiteralPath $worker -Encoding Ascii
# GUI-subsystem launcher: no console flash; only the temporary Explorer window is visible.
$vbs = Join-Path $rootWin 'run.vbs'
('CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""' + $worker + '""", 0, True') | Set-Content -LiteralPath $vbs -Encoding Ascii
$action = New-ScheduledTaskAction -Execute "$env:WINDIR/System32/wscript.exe" -Argument ('//B "' + $vbs + '"')
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 55)
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings | Out-Null
try {
    Start-ScheduledTask -TaskName $task
    $deadline = [DateTime]::UtcNow.AddSeconds(50)
    $result = Join-Path $rootWin 'result.txt'
    while (!(Test-Path -LiteralPath $result) -and [DateTime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 150 }
    $log = Join-Path $rootWin 'worker.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
    if (!(Test-Path -LiteralPath $result)) { throw 'Interactive fixture timed out' }
    if ((Get-Content -LiteralPath $result -Raw).Trim() -ne '0') { throw 'Interactive fixture failed' }
} finally {
    Unregister-ScheduledTask -TaskName $task -Confirm:$false
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw 'fixture task leaked' }
    Write-Output 'REVERSE_TASK_REMOVED'
}
