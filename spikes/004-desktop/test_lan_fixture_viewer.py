"""xj-f -> 147: authenticated synthetic-only viewer integration; no capture or input."""
import base64
import hmac
import os
from pathlib import Path
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time

PS = r'''
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
if($env:COMPUTERNAME -ine '147kf-59'){exit 8}
$port=__PORT__; $live=__LIVE__; $stream=__STREAM__; $liveStream=__LIVESTREAM__; $name='Hermes-Lan-Fixture-'+[Guid]::NewGuid().ToString('N')
$d=Join-Path $env:LOCALAPPDATA $name; $e=Join-Path $d 'Viewer.exe'; $registered=$false
try {
 [void](New-Item -ItemType Directory -Path $d)
 $src=Join-Path $d 'Viewer.cs'; [IO.File]::WriteAllBytes($src,[Convert]::FromBase64String([Console]::ReadLine()))
 [IO.File]::WriteAllText((Join-Path $d 'token.txt'),[Console]::ReadLine())
 & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /r:System.Drawing.dll /r:System.Windows.Forms.dll "/out:$e" $src
 if($LASTEXITCODE -ne 0){throw 'Compile failed'}
 $window=if($live){350}else{26}
 $run=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(-2); $run.EndBoundary=(Get-Date).AddMinutes(8).ToString('s')
 $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds ($window+10)) -DeleteExpiredTaskAfter (New-TimeSpan -Minutes 1)
 $arg=if($liveStream){[string]$port+' live-stream'}elseif($live){[string]$port+' live-once'}elseif($stream){[string]$port+' stream-fixture'}else{[string]$port}
 $action=New-ScheduledTaskAction -Execute $e -Argument $arg -WorkingDirectory $d
 $person=New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\Administrator" -LogonType Interactive
 Register-ScheduledTask -TaskName $name -Action $action -Principal $person -Trigger $run -Settings $settings | Out-Null
 $registered=$true; Start-ScheduledTask -TaskName $name
 $clock=[Diagnostics.Stopwatch]::StartNew(); $log=Join-Path $d 'viewer.log'; $seen=0; $active=$false
 while($clock.Elapsed.TotalSeconds -lt $window){
   if(Test-Path -LiteralPath $log){$rows=@(Get-Content -LiteralPath $log); for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}}
   $state=(Get-ScheduledTask -TaskName $name).State
   if($state -eq 'Running'){$active=$true} elseif($active -or $seen -gt 0){break}
   Start-Sleep -Milliseconds 100
 }
 if(Test-Path -LiteralPath $log){$rows=@(Get-Content -LiteralPath $log); for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}}
 $rc=(Get-ScheduledTaskInfo -TaskName $name).LastTaskResult; [Console]::WriteLine('RESULT '+$rc)
} finally {
 if($registered){Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $name -Confirm:$false}
 if(Test-Path -LiteralPath $d){Remove-Item -LiteralPath $d -Recurse -Force}
 if((Test-Path -LiteralPath $d) -or (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)){throw 'Cleanup failed'}
 [Console]::WriteLine('CLEAN')
}
'''


def read_exact(s, n):
    out = bytearray()
    while len(out) < n:
        part = s.recv(n-len(out))
        if not part:
            raise EOFError('unexpected disconnect')
        out.extend(part)
    return bytes(out)


def run(case):
    bridge_stream=case in ('stream-bridge-fixture','live-stream')
    bridge=bridge_stream or case in ('bridge-fixture','live-once')
    stream=case in ('stream','stream-drop')
    remote=49152+secrets.randbelow(16000)
    with socket.socket() as spare:
        spare.bind(('127.0.0.1',0)); local=spare.getsockname()[1]
    script=base64.b64encode(PS.replace('__PORT__',str(remote)).replace('__LIVE__','$true' if bridge else '$false').replace('__STREAM__','$true' if stream else '$false').replace('__LIVESTREAM__','$true' if bridge_stream else '$false').encode('utf-16le')).decode()
    ssh=Path(os.environ['WINDIR'])/'System32'/'OpenSSH'/'ssh.exe'
    key=Path.home()/'.ssh'/'id_ed25519_147'
    args=[str(ssh),'-4','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes',
          '-o','ProxyCommand=none','-o','ProxyJump=none','-o','ExitOnForwardFailure=yes','-o','ConnectTimeout=5',
          '-i',str(key),'-L',f'127.0.0.1:{local}:127.0.0.1:{remote}','Administrator@192.168.6.3',
          'powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',script]
    token=secrets.token_bytes(32)
    code=Path(__file__).with_name('LanFixtureViewer.cs').read_bytes()
    q=queue.Queue()
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
        def collect():
            for raw in p.stdout:
                line=raw.decode('ascii',errors='replace').strip()
                if line=='WAITING_WINDOW_PAINTED': print('147_WAITING_WINDOW_PAINTED',flush=True)
                q.put(line)
            q.put(None)
        threading.Thread(target=collect,daemon=True).start()
        lines=[]
        try:
            p.stdin.write(base64.b64encode(code)+b'\n'+base64.b64encode(token)+b'\n');p.stdin.close()
            while True:
                line=q.get(timeout=35); lines.append(line)
                if line is None: raise RuntimeError(f'viewer did not start: {lines}')
                if line.startswith('READY session='):break
            if bridge:
                env=os.environ.copy(); env['HERMES_LAN_PREVIEW_TOKEN']=base64.b64encode(token).decode('ascii')
                sender=['powershell.exe','-NoProfile','-NonInteractive','-File',str(Path(__file__).with_name('Run-SecureDxgiReadProbe.ps1')),'-LanPort',str(local)]
                if case in ('bridge-fixture','stream-bridge-fixture'):sender.append('-LanFixture')
                if bridge_stream:sender.append('-LanStream')
                print('147_VIEWER_READY',flush=True)
                assert subprocess.run(sender,env=env,timeout=335).returncode==0,'source probe did not complete'
            else:
                with socket.create_connection(('127.0.0.1',local),timeout=5) as s:
                    s.sendall(token if case!='wrong-token' else bytes(32))
                    if stream:
                        assert hmac.compare_digest(read_exact(s,32),token)
                        colors=[bytes((255,0,0,255))*(640*360),bytes((0,255,0,255))*(640*360)]
                        for i in range(12 if case=='stream' else 3):
                            s.sendall(colors[i%2]);assert read_exact(s,1)==bytes((i+1,))
                            time.sleep(.12)
                        if case=='stream':s.sendall(b'~')
                        else:s.sendall(colors[1][:16384]);s.shutdown(socket.SHUT_WR)
                    elif case!='wrong-token':
                        assert hmac.compare_digest(read_exact(s,32),token)
                        colors = ((255,0,0,255),(0,255,0,255)) if case=='good' else ((0,255,0,255),)
                        for i,color in enumerate(colors,1):
                            s.sendall(bytes(color)*(640*360))
                            if case=='good': assert read_exact(s,1)==bytes((i,))
                        if case=='good':s.sendall(b'~')
            while True:
                line=q.get(timeout=30 if bridge else 12)
                if line is None:break
                lines.append(line)
            assert p.wait(4)==0 and 'CLEAN' in lines,lines
        finally:
            if p.poll() is None:p.kill();p.wait(5)
    with socket.socket() as check:
        check.settimeout(2)
        assert check.connect_ex(('127.0.0.1',local))!=0,'forward still listening'
    return lines


if __name__=='__main__':
    assert os.getenv('COMPUTERNAME','').lower()=='xj-f'
    if len(sys.argv)>1:
        if sys.argv[1:] in (['--stream-bridge-fixture'],['--live-stream']):
            lines=run(sys.argv[1][2:]); paints=[s for s in lines if s.startswith('PAINT_STREAM ')]
            assert len(paints)==5 if sys.argv[1]=='--stream-bridge-fixture' else 2<=len(paints)<=8,lines
            assert paints==['PAINT_STREAM '+str(i) for i in range(1,len(paints)+1)],lines
            assert 'WAITING_WINDOW_PAINTED' in lines and lines.index('WAITING_WINDOW_PAINTED') < lines.index(paints[0]),lines
            assert all(s in lines for s in ('STREAM_WINDOW_CLOSED','DONE','RESULT 0','CLEAN')),lines
            print(', '.join(lines),flush=True);raise SystemExit(0)
        if sys.argv[1:]==['--stream-fixture']:
            for case,count,result in [('stream',12,'RESULT 0'),('stream-drop',3,'RESULT 8')]:
                lines=run(case); paints=[s for s in lines if s.startswith('PAINT_STREAM ')]
                assert paints==['PAINT_STREAM '+str(i) for i in range(1,count+1)],lines
                assert result in lines and 'STREAM_WINDOW_CLOSED' in lines,lines
                assert ('DONE' in lines)==(case=='stream'),lines
                print(case, count, result, 'WINDOW_CLOSED CLEAN',flush=True)
            raise SystemExit(0)
        assert sys.argv[1:] in (['--bridge-fixture'],['--live-once'])
        lines=run(sys.argv[1][2:]);assert all(s in lines for s in ('PAINT_LIVE_ONCE','DONE','RESULT 0','CLEAN')),lines
        print(', '.join(lines),flush=True);raise SystemExit(0)
    for case, expected in [('good',('PAINT_BLUE','PAINT_GREEN','DONE','RESULT 0')),
                           ('wrong-token',('REJECT_TOKEN','RESULT 3')),
                           ('wrong-color',('ERROR InvalidDataException','RESULT 1'))]:
        lines=run(case)
        assert all(marker in lines for marker in expected),lines
        assert case=='good' or not any(s.startswith('PAINT_') for s in lines),lines
        print(case, ', '.join(lines),flush=True)
