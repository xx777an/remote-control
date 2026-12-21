$ErrorActionPreference = 'Continue'
foreach ($p in 8850, 8860) {
    $c = New-Object System.Net.Sockets.TcpClient
    $task = $c.ConnectAsync('192.168.6.2', $p)
    $ok = $task.Wait(2500)
    Write-Output ("port " + $p + " reachable=" + $ok)
    $c.Close()
}
try {
    $r = Invoke-WebRequest -Uri 'http://192.168.6.2:8860/stats' -TimeoutSec 4 -UseBasicParsing
    Write-Output ("stats " + $r.Content)
} catch {
    Write-Output "stats request failed"
}
