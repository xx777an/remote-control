"""Install S8.1 into existing launchers; rollback via --rollback."""
import base64
import json
import re
import shutil
import socket
import subprocess as sp
import sys
import time
from pathlib import Path
import deploy_s73_daily as d

PEERS = [('192.168.6.3','147kf-59','id_ed25519_147','rtc_launch.ps1','py.exe -3'), ('192.168.6.4','AI9H365-880M','id_ed25519_remote','rtc_launch_ai9.ps1','C:/rtc/s63-trial/runtime/python.exe')]
BUNDLE = d.CLIENT
HOST = d.ROOT_LIVE
SCRIPT = 'clipboard_session_s81.py'
CONFIG = 'session-s81.json'
CAPTURE = d.ROOT/'spikes/008-audio/rtc_audio_capture.exe'
ENCODER = Path('C:/Program Files/ImageMagick-7.1.2-Q16-HDRI/ffmpeg.exe')
PLAYER = d.ROOT/'tmp/ffplay-s81.exe'

def scp(path, peer, dest):
    sp.run(['scp',*d.old.options(peer),'-o','StrictHostKeyChecking=yes',str(path),d.old.target(peer)+':'+dest],check=True,timeout=100)

def assert_hash(peer, path, source):
    assert d.ps(f"(Get-FileHash -LiteralPath '{path}' -Algorithm SHA256).Hash", peer) == d.digest(source), path

def change_host(enable):
    names = (SCRIPT, CONFIG) if enable else ('clipboard_session.py','session.json')
    args = f'"{HOST/names[0]}" listen "{HOST/names[1]}"'
    d.ps(f'''$name='{d.TASK}'
    $connections=@(Get-NetTCPConnection -LocalPort {d.PORT} -State Established -ErrorAction SilentlyContinue)
    if ($connections.Count -and ${str(enable).lower()}) {{throw 'Active remote clipboard session; leave listener intact'}}
    Stop-ScheduledTask -TaskName $name''')
    for _ in range(30):
        try:
            with socket.create_connection(('192.168.6.2',d.PORT),.2):
                pass
        except OSError:
            break
        time.sleep(.2)
    return d.ps(f'''$name='{d.TASK}'; $t=Get-ScheduledTask -TaskName $name
    $a=New-ScheduledTaskAction -Execute $t.Actions[0].Execute -Argument '{args}' -WorkingDirectory '{HOST}'
    Set-ScheduledTask -TaskName $name -Action $a | Out-Null
    Start-ScheduledTask -TaskName $name
    Start-Sleep -Milliseconds 900
    $t=Get-ScheduledTask -TaskName $name
    if ($t.Actions[0].Arguments -cne '{args}') {{throw 'Host action mismatch'}}
    'LISTENER_OK' ''')

def switch(peer, enable):
    name=f'C:/rtc/{peer[3]}'
    return d.ps(f'''$p='{name}'; $backup=$p+'.pre-s81.bak'; $tmp=$p+'.s81.tmp'
    if (${str(enable).lower()}) {{
        $v=[IO.File]::ReadAllText($p)
        $old='{BUNDLE}/clipboard_session.py view {BUNDLE}/session.json'
        if ([regex]::Matches($v,[regex]::Escape($old)).Count -ne 1) {{throw 'Unexpected daily launcher'}}
        if (Test-Path -LiteralPath $backup) {{throw 'Backup exists'}}
        $v=$v.Replace($old,'{BUNDLE}/{SCRIPT} view {BUNDLE}/{CONFIG}')
        $tokens=$null; $errors=$null
        [void][System.Management.Automation.Language.Parser]::ParseInput($v,[ref]$tokens,[ref]$errors)
        if ($errors.Count) {{throw 'Launcher parse error'}}
        [IO.File]::WriteAllText($tmp,$v,(New-Object Text.UTF8Encoding($true)))
        [IO.File]::Replace($tmp,$p,$backup)
        if ([IO.File]::ReadAllText($p) -cne $v) {{throw 'Launcher mismatch'}}
    }} elseif (Test-Path -LiteralPath $backup) {{
        Copy-Item -LiteralPath $backup -Destination $tmp -Force
        [IO.File]::Replace($tmp,$p,$null)
        if ((Get-FileHash $p).Hash -ne (Get-FileHash $backup).Hash) {{throw 'Rollback mismatch'}}
    }}
    (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash''', peer)

def stage():
    assert ENCODER.is_file() and CAPTURE.is_file() and PLAYER.is_file()
    cfg=json.loads((HOST/'session.json').read_text())
    cfg.update(audio_capture=CAPTURE.as_posix(),audio_encoder=ENCODER.as_posix())
    shutil.copyfile(d.TOOLS/'clipboard_session.py', HOST/SCRIPT)
    shutil.copyfile(d.TOOLS/'rtc_audio.py', HOST/'rtc_audio.py')
    (HOST/CONFIG).write_text(json.dumps(cfg),encoding='ascii')
    for peer in PEERS:
        ident=peer[1]
        assert d.ps('$env:COMPUTERNAME',peer).casefold() == ident.casefold()
        old=d.ps(f"[IO.File]::ReadAllText('C:/rtc/{peer[3]}')",peer)
        assert old.count(f'{BUNDLE}/clipboard_session.py view {BUNDLE}/session.json') == 1, ident
        match=re.search(r'-- (C:/rtc/rtc_v[0-9]+\.exe)',old)
        assert match and d.ps(f"(Test-Path -LiteralPath '{match[1]}').ToString()",peer)=='True', ident
        if peer == PEERS[0]:
            player=d.ps("(Get-Command ffplay.exe).Source",peer).replace(chr(92),'/')
            assert_hash(peer,player,PLAYER)
        else:
            player=BUNDLE+'/ffplay-s81.exe'
            scp(PLAYER,peer,player)
            assert_hash(peer,player,PLAYER)
        client=json.loads(d.ps(f"[IO.File]::ReadAllText('{BUNDLE}/session.json')",peer))
        client.update(audio_player=player)
        local=d.ROOT/f'tmp/s81-config-{ident}.json'
        local.write_text(json.dumps(client),encoding='ascii')
        for source,target in [(d.TOOLS/'clipboard_session.py',SCRIPT),(d.TOOLS/'rtc_audio.py','rtc_audio.py'),(local,CONFIG)]:
            path=f'{BUNDLE}/{target}'
            scp(source,peer,path)
            assert_hash(peer,path,source)
        out=d.ps(f"& '{player}' -version | Select-Object -First 1",peer)
        assert out.startswith('ffplay version '), out
        print(ident,'STAGED',match[1],flush=True)

def probe(peer, enable):
    names=(SCRIPT,CONFIG) if enable else ('clipboard_session.py','session.json')
    out=d.ps(f"& {peer[4]} {BUNDLE}/{names[0]} probe {BUNDLE}/{names[1]}; if ($LASTEXITCODE) {{throw 'Probe failed'}}",peer)
    wanted=['S61_PEER_READY']+(['S61_AUDIO_PEER_READY'] if enable else [])
    assert out.splitlines()==wanted,(peer[1],out)
    print(peer[1],';'.join(wanted),flush=True)

def main():
    if sys.argv[1:]==['--rollback']:
        for p in PEERS:
            print(p[1],switch(p,False))
        print(change_host(False))
        for p in PEERS:
            probe(p,False)
        return
    stage()
    # Check the live host before touching the service and avoid rolling it back
    # if the only problem was an existing user's session.
    for p in PEERS:
        probe(p,False)
    if d.ps(f"@(Get-NetTCPConnection -LocalPort {d.PORT} -State Established -ErrorAction SilentlyContinue).Count") != '0':
        raise RuntimeError('Active remote session; no service or launcher changed')
    modified=[]
    try:
        print(change_host(True),flush=True)
        for p in PEERS:
            probe(p,True)
        for p in PEERS:
            modified.append(p)
            print(p[1], 'DAILY_ENTRY_SHA256',switch(p,True),flush=True)
        for p in PEERS:
            probe(p,True)
    except Exception:
        for p in modified:
            print(p[1], 'ROLLBACK_SHA256',switch(p,False),flush=True)
        if SCRIPT in d.ps(f"(Get-ScheduledTask -TaskName '{d.TASK}').Actions[0].Arguments"):
            print(change_host(False),flush=True)
        raise

if __name__=='__main__':
    main()
