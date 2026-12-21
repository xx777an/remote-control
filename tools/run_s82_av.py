"""Bounded cross-machine A/V probe; leaves both daily launchers unchanged."""
import json
import os
import subprocess as sp
import sys
import time
from pathlib import Path
import deploy_s81_daily as d

PEER=d.PEERS[1] if '--ai9' in sys.argv[1:] else d.PEERS[0]
BASE=d.BUNDLE+'/s82-av-probe'
EXE='C:/rtc/rtc_s82_probe.exe'
TASK='Hermes-RTC-S82-AV-Probe'

def ps(s): return d.d.ps(s,PEER)

def main():
    assert d.d.ps("@([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpConnections() | Where-Object {$_.LocalEndPoint.Port -eq 8856 -and $_.State -eq [Net.NetworkInformation.TcpState]::Established}).Count")=='0', 'existing remote session; no test launched'
    assert ps("[string]@(Get-Process rtc_v34,rtc_s82_probe -ErrorAction SilentlyContinue).Count")=='0', 'main viewer in use'
    ps(f"if(Test-Path '{BASE}'){{throw 'probe directory already exists'}}; New-Item -ItemType Directory '{BASE}' | Out-Null; 'session-s81.json','peer.pem','peer.key','ca.pem','clipboard_text.py','clipboard_filewire.py','clipboard_file_session.py','clipboard_virtual.dll','rtc_drop_session.py','rtc_drop_reverse.py','rtc_drop.py','resolve.exe' | ForEach-Object {{Copy-Item ('{d.BUNDLE}/'+$_) '{BASE}'}}")
    source=None
    try:
        for name in ('clipboard_session.py','rtc_audio.py','check_s82_av_receiver.py'):
            d.scp(d.d.TOOLS/name,PEER,BASE+'/'+name)
        d.scp(d.d.ROOT/'tmp/s82_av_meter.exe',PEER,BASE+'/s82_av_meter.exe')
        d.scp(d.d.ROOT/'tmp/s82_endpoint.exe',PEER,BASE+'/s82_endpoint.exe')
        d.scp(d.d.ROOT/'spikes/005-video/cpp/vpldec/bin-s82/ffdec_client.exe',PEER,EXE)
        driver=os.environ.get('RTC_TEST_SDL','')
        assert driver in ('','directsound','winmm','wasapi','lowbuf')
        ps(f'''$dir='{BASE}'
        $script='Set-Location {BASE}; $env:RTC_TEST_SDL="{driver}"; & ./s82_endpoint.exe > endpoint.log; & {PEER[4]} -B check_s82_av_receiver.py *> s82-av.log'
        [IO.File]::WriteAllText($dir+'/probe.ps1',$script)
        $arg='-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File {BASE}/probe.ps1'
        $a=New-ScheduledTaskAction -Execute powershell.exe -Argument $arg
        $p=New-ScheduledTaskPrincipal -UserId ($env:COMPUTERNAME+([char]92)+'Administrator') -LogonType Interactive
        $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 45) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName '{TASK}' -Action $a -Principal $p -Settings $s | Out-Null
        Start-ScheduledTask '{TASK}'
        for($i=0;$i -lt 28;$i++){{if(Test-Path "$dir/s82-av.ready"){{'READY';break}};Start-Sleep -Milliseconds 250}}
        if(Test-Path "$dir/s82-av.log"){{Get-Content "$dir/s82-av.log" -Tail 12}}''')
        # Read the marker separately and never start playback if viewer startup failed.
        ready=ps(f"if(Test-Path '{BASE}/s82-av.ready'){{Get-Content '{BASE}/s82-av.ready'}} else {{Get-Content '{BASE}/s82-av.log' -Tail 18}}")
        print('RECEIVER',ready,flush=True)
        assert ready.isdigit(),ready
        source=sp.Popen([sys.executable,'-B',str(d.d.TOOLS/'check_s82_av_source.py')])
        log=ps(f'''for($i=0;$i -lt 105;$i++){{if((Get-ScheduledTask '{TASK}').State -ne 'Running'){{break}};Start-Sleep -Milliseconds 250}}
        Get-Content '{BASE}/endpoint.log'; Get-Content '{BASE}/s82-av.log' | Select-String 'INPUT_DESKTOP|AV_RESULT|AUDIO_|audio open|Failed to open|Failed to initialize|error' | ForEach-Object {{$_.Line}}''')
        print(log,flush=True)
        result=[line.split('AV_RESULT ',1)[1] for line in log.splitlines() if line.startswith('AV_RESULT ')]
        if result:
            out=d.d.ROOT/('tmp/s82-av-result-ai9.json' if PEER==d.PEERS[1] else 'tmp/s82-av-result.json')
            out.write_text(json.dumps(json.loads(result[-1])),encoding='ascii')
    finally:
        if source and source.poll() is None:
            source.terminate(); source.wait(timeout=3)
        ps(f"$t=Get-ScheduledTask '{TASK}' -ErrorAction SilentlyContinue; if($t){{if($t.State -eq 'Running'){{Stop-ScheduledTask '{TASK}'}}; Unregister-ScheduledTask '{TASK}' -Confirm:$false}}; Remove-Item '{BASE}' -Recurse -Force; Remove-Item '{EXE}' -Force -ErrorAction SilentlyContinue; exit 0")

if __name__=='__main__': main()
