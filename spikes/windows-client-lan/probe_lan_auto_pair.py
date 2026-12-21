"""Qualification of the pinned auto-identity ZIP on the two approved LAN QA PCs."""
import asyncio
import base64
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import subprocess
import sys
import zipfile

APP = 'RemoteClientLanTrial'
PIN = 'e07c243a84df02274b587f977d4bb8ad4b1acc3d5372c4a67a1be065e4a39d2e'
NAMES = ('xj-f', '126k-47lp')
IPS = ('192.168.6.2', '192.168.6.146')
TOKEN = b'S91 fixture only'
TCP, UDP = 49874, 49873


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


async def worker(side):
    require(side in (0, 1) and os.environ['COMPUTERNAME'].lower() == NAMES[side], 'wrong QA console')
    root = Path(__file__).resolve().parent
    require(root.name == APP and root.parent.parent.name == 'HermesRtcTrial' and
            re.fullmatch(r'lan-[0-9a-f]{8}', root.parent.name), 'wrong QA staging path')
    sys.path.insert(0, str(root))
    from lan_auto_identity import configure
    from lan_backend import Backend, load_config
    profile = root / 'qa-fresh-profile'
    profile.mkdir()
    code, path = configure(profile, IPS[side])
    require(configure(profile, IPS[side]) == (code, path), 'identity changed on restart')
    cfg = json.loads(path.read_bytes())
    require(cfg['peers'] == {}, 'already enrolled')

    async def echo(reader, writer):
        try:
            async with asyncio.timeout(8):
                b = await reader.readexactly(len(TOKEN))
                require(b == TOKEN, 'foreign fixture bytes')
                writer.write(b'ack:' + b)
                await writer.drain()
                await reader.read(1)
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with asyncio.timeout(58), await asyncio.start_server(echo, '127.0.0.1', 0) as fixture:
        p = fixture.sockets[0].getsockname()[1]
        cfg.update(clipboard=False, audio=False, drop=False, channels={k:p for k in ('http', 'input', 'cursor')})
        cfg['listen']['port'] = TCP
        qa = path.with_name('qa.json')
        with qa.open('x', encoding='ascii') as f:
            json.dump(cfg, f)
        print('QA_CODE', code, flush=True)
        await Backend(load_config(qa)).run()


async def coordinate(archive):
    from stage_pair_trial import BASE, REMOTE, HOST, PEER, PEER_NAME, DEST, SSH_OPTS, ps, upload
    require(os.environ['COMPUTERNAME'].lower() == NAMES[0] and (HOST, PEER, PEER_NAME) == (*IPS, NAMES[1]),
            'only the approved two-machine QA pair is supported')
    require((await asyncio.to_thread(ps, '$env:COMPUTERNAME', True)).casefold() == NAMES[1], 'unexpected SSH host identity')
    with archive.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == PIN, 'unexpected candidate ZIP')
    tag = 'lan-' + secrets.token_hex(4)
    local = BASE.resolve() / tag
    remote = REMOTE + '/' + tag
    rule = 'Hermes-Rtc-Verify-' + tag
    local_owned = remote_owned = False
    agents = []

    ports = {}
    pw = f'{secrets.randbelow(999999):06d}'
    async def action(i, *words):
        pipe = agents[i].stdin
        pipe.write((' '.join(words) + chr(10)).encode('ascii'))
        await pipe.drain()
    async def event(i, *want):
        line = (await asyncio.wait_for(agents[i].stdout.readline(), 13)).decode('ascii', errors='replace').strip()
        parts = line.split()
        require(parts[:len(want)] == list(want), f'{NAMES[i]}: expected {want[0]}, observed {parts[0] if parts else "EOF"}')
        return parts[len(want):]
    async def attach(i):
        local_ports = [int(x) for x in await event(i, 'VIEW')]
        require(len(local_ports)==3, 'wrong attachment count')
        ports[i] = local_ports
        if i:
            remote_probe = (f"$bytes=[Text.Encoding]::ASCII.GetBytes('{TOKEN.decode('ascii')}'); "
                            f"foreach($n in {','.join(map(str,local_ports))}){{"
                            "$c=[Net.Sockets.TcpClient]::new(); try{$c.Connect('127.0.0.1',$n); "
                "$s=$c.GetStream(); $s.ReadTimeout=4500; $s.Write($bytes,0,$bytes.Length); "
                "$b=[byte[]]::new($bytes.Length+4); $k=0; while($k -lt $b.Length){"
                "$nread=$s.Read($b,$k,$b.Length-$k); if($nread -eq 0){throw 'relay EOF'}; $k+=$nread}; "
                f"if([Text.Encoding]::ASCII.GetString($b) -ne 'ack:{TOKEN.decode('ascii')}'){{throw 'wrong attachment'}}"
                "}finally{$c.Dispose()}}; 'ATTACHED'")
            require(await asyncio.to_thread(ps, remote_probe, True) == 'ATTACHED', 'remote attachment mismatch')
            return
        for p in local_ports:
            r, w = await asyncio.open_connection('127.0.0.1', p)
            try:
                w.write(TOKEN)
                await w.drain()
                require(await asyncio.wait_for(r.readexactly(len(TOKEN)+4), 5) == b'ack:'+TOKEN, 'attachment mismatch')
            finally:
                w.close()
                await w.wait_closed()
    async def end(i):
        await action(i, 'END')
        await asyncio.gather(*(event(j, 'CLOSED') for j in range(2)))
        for index, group in ports.items():
            if index:
                remote_probe = (f"foreach($n in {','.join(map(str,group))}){{"
                                "$c=[Net.Sockets.TcpClient]::new(); try{$c.Connect('127.0.0.1',$n)} "
                                "catch [Net.Sockets.SocketException]{} finally{$open=$c.Connected; $c.Dispose()}; "
                                "if($open){throw 'port still open'}}; 'CLOSED'")
                require(await asyncio.to_thread(ps, remote_probe, True) == 'CLOSED', 'remote attachment still open')
                continue
            for p in group:
                try:
                    _, w = await asyncio.open_connection('127.0.0.1', p)
                except OSError:
                    continue
                w.close()
                await w.wait_closed()
                raise RuntimeError('controller attachment port remained open')
        ports.clear()
    try:
        require(not local.exists(), 'local stage collision')
        local.mkdir(parents=True, exist_ok=False)
        local_owned = True
        print('QA_AUTO_RUN', tag, flush=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(local)
        helper = Path(__file__).resolve()
        shutil.copyfile(helper, local / APP / helper.name)
        await asyncio.to_thread(ps, f"if(Test-Path -LiteralPath '{remote}'){{throw 'stage collision'}}; New-Item -ItemType Directory -Path '{remote}' | Out-Null", True)
        remote_owned = True
        await asyncio.to_thread(upload, [archive, helper], remote)
        await asyncio.to_thread(ps, f"if((Get-FileHash -LiteralPath '{remote}/{archive.name}').Hash -ne '{PIN}'){{throw 'candidate checksum'}}; "
                                    f"Expand-Archive -LiteralPath '{remote}/{archive.name}' -DestinationPath '{remote}'; "
                                    f"Move-Item -LiteralPath '{remote}/{helper.name}' -Destination '{remote}/{APP}/{helper.name}'", True)
        paths = (local.as_posix() + '/' + APP, remote + '/' + APP)
        for i, directory in enumerate(paths):
            exe = str(PureWindowsPath(directory) / 'runtime' / 'python.exe')
            script = directory + '/' + helper.name
            checked = await asyncio.to_thread(ps, f"(Get-FileHash -LiteralPath '{script}').Hash", bool(i))
            require(checked.lower() == hashlib.sha256(helper.read_bytes()).hexdigest(), 'fixture checksum mismatch')

            base = f"-Direction Inbound -Action Allow -Profile Any -Program '{exe}' -RemoteAddress {IPS[1-i]}"
            await asyncio.to_thread(ps, f"New-NetFirewallRule -Name '{rule}-T' -DisplayName '{rule}-T' {base} -LocalAddress {IPS[i]} -LocalPort {TCP} -Protocol TCP | Out-Null; "
                                        f"New-NetFirewallRule -Name '{rule}-U' -DisplayName '{rule}-U' {base} -LocalAddress {IPS[i]},192.168.6.255 -LocalPort {UDP} -Protocol UDP | Out-Null", bool(i))
            args = [exe, '-I', '-B', script, '--worker', str(i)]
            if i:
                body = f"& '{exe}' -I -B '{script}' --worker {i}; exit $LASTEXITCODE"
                args = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                        base64.b64encode(body.encode('utf-16-le')).decode('ascii')]
            agents.append(await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=None))
        codes = [(await event(i, 'QA_CODE'))[0] for i in range(2)]
        require(codes[0] != codes[1] and all(re.fullmatch(r'[A-Z2-7]{25}[AEIMQUY4]', c) for c in codes), 'wrong identity codes')
        await asyncio.gather(*(event(i, 'READY') for i in range(2)))
        print('QA_AUTO_LAN_READY local_identities=2 existing_peers=0', flush=True)
        for i in range(2):
            await action(i, 'PASSWORD', pw)
        for ctrl, host in ((0,1),(1,0)):
            # Test actual discovery on each arm from each side, never supply an address to CONNECT.
            await action(ctrl, 'CONNECT', codes[host], str((int(pw)+1)%1000000).zfill(6))
            require(await event(ctrl, 'ERROR') == ['NOT_ADMITTED'], 'wrong password was not rejected')
            await event(ctrl, 'CLOSED')
            await action(ctrl, 'CONNECT', codes[host], pw)
            await asyncio.gather(event(host, 'HOST'), attach(ctrl))
            await end(host)
            await action(ctrl, 'CONNECT', codes[host], '-')
            require(await event(host, 'REQUEST') == [codes[ctrl]], 'requester identity mismatch')
            await action(host, 'ACCEPT')
            await asyncio.gather(event(host, 'HOST'), attach(ctrl))
            await end(ctrl)
            print('QA_AUTO_LAN_PASS', f'controller={NAMES[ctrl]}', f'host={NAMES[host]}', 'authorization=password+approval attachments=3 cleanup=verified', flush=True)
        for i in range(2):
            await action(i, 'QUIT')
        require(await asyncio.gather(*(asyncio.wait_for(p.wait(), 8) for p in agents)) == [0,0], 'sidecar quit failed')
    finally:
        for p in agents:
            if p.returncode is None:
                p.stdin.close()
                with suppress(TimeoutError):
                    await asyncio.wait_for(p.wait(), 8)
        for i in reversed(range(2)):
            if not (remote_owned if i else local_owned):
                continue
            directory = remote if i else local.as_posix()
            cleanup = (f"$d='{directory}'; if(Test-Path -LiteralPath $d){{Remove-Item -Recurse -Force -LiteralPath $d}}; "
                       f"$rules=@(Get-NetFirewallRule -Name '{rule}-T','{rule}-U' -ErrorAction SilentlyContinue); "
                       "if($rules.Count){$rules | Remove-NetFirewallRule}; "
                       f"$left=@(Get-NetFirewallRule -Name '{rule}-T','{rule}-U' -ErrorAction SilentlyContinue).Count; "
                       "if((Test-Path -LiteralPath $d) -or $left){throw 'QA cleanup incomplete'}; 'CLEAN'")
            require(await asyncio.to_thread(ps, cleanup, bool(i)) == 'CLEAN', NAMES[i]+' cleanup failed')
            print('QA_AUTO_LAN_CLEAN', NAMES[i], flush=True)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        asyncio.run(worker(int(sys.argv[2])))
    elif len(sys.argv) == 2:
        asyncio.run(coordinate(Path(sys.argv[1]).resolve(strict=True)))
    else:
        raise SystemExit('usage: probe_lan_auto_pair.py PINNED_ZIP')
