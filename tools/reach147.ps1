$ErrorActionPreference = 'SilentlyContinue'
foreach ($p in 8850, 8860) {
  $c = New-Object System.Net.Sockets.TcpClient
  $ok = $c.ConnectAsync('192.168.6.2', $p).Wait(2000)
  "port $p reachable=$ok"
  $c.Close()
}
try { (Invoke-WebRequest -Uri 'http://192.168.6.2:8860/stats' -TimeoutSec 3 -UseBasicParsing).Content } catch { "stats failed: $($_.Exception.Message)" }
