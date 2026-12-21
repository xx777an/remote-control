# Only triage a staged app's exact LAN-side server sockets; leave the listener intact.
param([string]$Root,[string]$OwnIp,[string]$PeerIp,[int]$Port)
$ErrorActionPreference='Stop'
if (!(Test-Path -LiteralPath (Join-Path $Root 'verify-viewer.on'))) {throw 'QA marker missing'}
if ((Split-Path (Split-Path $Root) -Leaf) -notmatch '^lan-[0-9a-f]{8}$') {throw 'not a tagged candidate'}
$dir=(Resolve-Path -LiteralPath $Root).Path
$rt=Join-Path $dir 'runtime/python.exe'
$app=Join-Path $dir 'RemoteClientLanTrial.exe'
$cfg=Get-Content -Raw -LiteralPath (Join-Path $dir 'device/config.json') | ConvertFrom-Json
if ($cfg.listen.address -ne $OwnIp -or $cfg.listen.port -ne $Port) {throw 'unexpected trial bind address'}
function CandidateRows {
    $local=[regex]::Escape($OwnIp+':'+$Port)
    foreach ($line in (& "$env:SystemRoot/System32/netstat.exe" -ano -p tcp)) {
        if ($line -match ('^\s*TCP\s+'+$local+'\s+([0-9.]+):([0-9]+)\s+(LISTENING|ESTABLISHED)\s+(\d+)\s*$')) {
            [pscustomobject]@{Peer=$Matches[1]; PeerPort=[int]$Matches[2]; State=$Matches[3]; Owner=[int]$Matches[4]}
        }
    }
}
$rows=@(CandidateRows)
$listeners=@($rows | Where-Object State -eq 'LISTENING')
$active=@($rows | Where-Object {$_.State -eq 'ESTABLISHED' -and $_.Peer -eq $PeerIp})
$owners=@($active | Select-Object -ExpandProperty Owner -Unique)
if ($owners.Count -ne 1) {throw 'active trial sockets lack a unique owner'}
$owner=$owners[0]
if ($listeners.Count -gt 1 -or ($listeners.Count -eq 1 -and $listeners[0].Owner -ne $owner)) {throw 'unexpected listener owner'}
$p=Get-CimInstance Win32_Process -Filter ('ProcessId='+$owner)
$parent=Get-CimInstance Win32_Process -Filter ('ProcessId='+$p.ParentProcessId)
if ($p.ExecutablePath -ne $rt -or $parent.ExecutablePath -ne $app) {throw 'not owned by candidate app'}
$seed=$active
if ($seed.Count -lt 2) {throw 'expected the control and active media sockets'}
Add-Type -TypeDefinition @'
using System;
using System.Net;
using System.Runtime.InteropServices;
public static class QaReset {
    [StructLayout(LayoutKind.Sequential)] private struct Row { public uint state, la, lp, ra, rp; }
    [DllImport("iphlpapi.dll", ExactSpelling=true)] private static extern uint SetTcpEntry(ref Row r);
    private static uint Port(int p) { return (ushort)IPAddress.HostToNetworkOrder(unchecked((short)p)); }
    public static object End(string local, int lp, string remote, int rp) {
        var row = new Row { state = 12, la = BitConverter.ToUInt32(IPAddress.Parse(local).GetAddressBytes(), 0),
            lp = Port(lp), ra = BitConverter.ToUInt32(IPAddress.Parse(remote).GetAddressBytes(), 0), rp = Port(rp) };
        return SetTcpEntry(ref row).ToString();
    }
}
'@
$count=0
foreach ($conn in $seed) {
    $rc=[QaReset]::End($OwnIp,$Port,$PeerIp,$conn.PeerPort)
    if ($rc -eq '0') {$count++}
}
if ($count -lt 1) {throw 'no candidate socket was reset'}
$until=[DateTime]::UtcNow.AddSeconds(14)
do {
    Start-Sleep -Milliseconds 200
    $rows=@(CandidateRows)
    $left=@($rows | Where-Object {$_.State -eq 'ESTABLISHED' -and $_.Owner -eq $owner -and $_.Peer -eq $PeerIp})
} until (!$left -or [DateTime]::UtcNow -gt $until)
if ($left) {throw 'candidate still has established links'}
$after=Get-CimInstance Win32_Process -Filter ('ProcessId='+$owner)
if ($after.ExecutablePath -ne $rt -or $after.CreationDate -ne $p.CreationDate) {throw 'candidate backend unexpectedly changed'}
$checked=@($rows | Where-Object State -eq 'LISTENING')
# Read-only listener evidence is advisory after the reset. Even if another
# endpoint appears in the OS table, fresh mutual TLS and a new rendered
# frame are still mandatory before the caller accepts recovery.
$other=@($checked | Where-Object Owner -ne $owner)
# If Windows omits LISTENING rows, the controller proves availability by reconnecting.
'QA_SOCKET_RESET initial='+$seed.Count+' reset='+$count+' oldEstablished=0 sameBackend=1 listenerBefore='+$listeners.Count+' listenerAfter='+$checked.Count+' otherListenerAfter='+$other.Count
