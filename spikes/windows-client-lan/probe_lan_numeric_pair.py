"""Internal numeric variant of probe_lan_auto_pair; synthetic LAN traffic only."""
import asyncio
import base64
from contextlib import AsyncExitStack, suppress
from functools import partial
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import sys
from types import SimpleNamespace
import zipfile

APP = 'RemoteClientLanTrial'
ARCHIVE = 'RemoteClientLanTrial-S9.1-nine-digit-internal-qa.zip'
PIN = '94187271923e4cfe77317f5debc434e06447cb7ed07b5859250b8d5a5ff55a5b'
NAMES = ('xj-f', '126k-47lp')
IPS = ('192.168.6.2', '192.168.6.146')
TCP, UDP, DEFAULT_UDP = 49874, 49883, 49873
LOOPBACK = '127.0.0.1'
FILES = ('runtime/python.exe', 'rtc-lan-auth9.exe', 'lan_auto_identity.py', 'lan_backend.py',
         'lan_numeric_backend.py', 'lan_discovery.py', 'lan_numeric_ipc.py',
         'lan_numeric_bridge.py', 'lan_numeric_state.py')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


async def worker(side):
    require(side in (0, 1) and os.environ['COMPUTERNAME'].lower() == NAMES[side], 'wrong QA PC')
    root = Path(__file__).resolve().parent
    tag = root.parent.name
    require(root.name == APP and root.parent.parent.name == 'HermesRtcTrial' and
            re.fullmatch(r'lan9-[0-9a-f]{8}', tag), 'wrong QA staging path')
    require(Path(sys.executable).resolve() == root / 'runtime/python.exe', 'wrong runtime')
    sys.path.insert(0, str(root))
    import lan_discovery
    from lan_auto_identity import configure, operator, write_private
    from lan_backend import CHANNELS, load_config
    from lan_numeric_backend import NumericBackend

    require(CHANNELS == ('http', 'input', 'cursor'), 'unexpected channel map')
    # Keep room for the full SPKI in the state path and the Windows
    # atomic DPAPI/pin staging leaf; the unmodified package uses Win32 paths.
    profile = root.parent / 'p'
    profile.mkdir()
    code, path = configure(profile, IPS[side], numeric=True)
    require(configure(profile, IPS[side], numeric=True) == (code, path), 'identity changed on restart')
    settings = json.loads(path.read_bytes())
    require(settings['numeric'] is True and settings['peers'] == {}, 'not a fresh numeric profile')
    # The default UDP port can be in use by a daily instance. Change only this
    # process's port; retain the real directed-broadcast protocol and nonce checks.
    require(lan_discovery.DISCOVERY_PORT == DEFAULT_UDP, 'unexpected default discovery port')
    scope = lan_discovery._lan_scope(IPS[side])
    require(str(scope.network.broadcast_address) == '192.168.6.255', 'unexpected QA subnet')
    lan_discovery.DISCOVERY_PORT = UDP

    async def resolve(locator, **kwargs):
        endpoint = await lan_discovery.resolve(locator, **kwargs)
        require(endpoint == (IPS[1-side], TCP), 'discovery resolved outside approved QA endpoint')
        print('QA_RESOLVED', *endpoint, flush=True)
        return endpoint

    counts = [0] * 9  # per stream: accepted, exact payload, closed
    faults = []
    active = []

    def payload(index):
        return bytes((0, 254, index)) + tag.encode('ascii') + CHANNELS[index].encode('ascii')

    def sink(index):
        async def echo(reader, writer):
            start = index * 3
            counts[start] += 1
            try:
                async with asyncio.timeout(20):
                    value = await reader.readexactly(len(payload(index)))
                    require(value == payload(index), 'wrong synthetic stream payload')
                    counts[start+1] += 1
                    writer.write(value)
                    await writer.drain()
                    require(await reader.read(1) == b'', 'unexpected trailing bytes')
            except ConnectionResetError:
                if counts[start+1] != counts[start]:
                    faults.append('early reset')
            except (OSError, EOFError, TimeoutError, RuntimeError):
                faults.append('synthetic sink failed')
            finally:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
                counts[start+2] += 1
        return echo

    class Fixture(NumericBackend):
        async def receipt(self, msg):
            registration = msg['event'] == 'registration' and self.registration_request is not None
            await super().receipt(msg)
            if registration and self.registration_request is None:
                # The production receipt has saved DPAPI state and sent the
                # password update. FIFO on the broker pipe orders it before use.
                require((self.state.root / 'registration.dpapi').is_file(), 'registration not published')
                self.event('QA_PASSWORD_READY')

        async def command(self, words):
            if words == ['QA_STATS']:
                require(not faults, 'synthetic sink reported a fault')
                self.event('QA_STATS', *counts)
            elif len(words) == 4 and words[0] == 'QA_STREAMS':
                require(not active, 'previous test sockets still held')
                ports = tuple(map(int, words[1:]))
                require(ports == self.lease.local_ports and self.lease.published, 'ports not owned by admitted viewer')
                async with asyncio.timeout(10):
                    for index, port in enumerate(ports):
                        rd, wr = await asyncio.open_connection(LOOPBACK, port)
                        active.append((rd, wr, port))
                        token = payload(index)
                        wr.write(token)
                        await wr.drain()
                        require(await rd.readexactly(len(token)) == token, 'roundtrip bytes mismatch')
                self.event('QA_ROUNDTRIPS', *CHANNELS)
            elif words == ['QA_REVOKED']:
                require(self.lease is None and len(active) == 3, 'lease or synthetic socket state incorrect')
                async with asyncio.timeout(9):
                    for rd, wr, port in active:
                        with suppress(ConnectionResetError):
                            require(await rd.read(1) == b'', 'data received after revocation')
                        wr.close()
                        with suppress(OSError):
                            await wr.wait_closed()
                        try:
                            _, reopened = await asyncio.open_connection(LOOPBACK, port)
                        except ConnectionRefusedError:
                            continue
                        reopened.close()
                        await reopened.wait_closed()
                        raise RuntimeError('viewer listener survived revocation')
                active.clear()
                self.event('QA_REVOKED', *CHANNELS)
            else:
                await super().command(words)

    async with asyncio.timeout(120), AsyncExitStack() as servers:
        sinks = {}
        for index, name in enumerate(CHANNELS):
            server = await servers.enter_async_context(await asyncio.start_server(sink(index), LOOPBACK, 0))
            sinks[name] = server.sockets[0].getsockname()[1]
        settings.update(clipboard=False, audio=False, drop=False, channels=sinks)
        settings['listen']['port'] = TCP
        qa = path.with_name('numeric-qa.json')
        write_private(qa, json.dumps(settings).encode('ascii'), operator())
        cfg = load_config(qa)
        cfg.discovery = SimpleNamespace(start=partial(lan_discovery.start, discovery_port=UDP), resolve=resolve)
        cfg.device_name = NAMES[side].encode('ascii')
        print('QA_CODE', code, flush=True)
        try:
            await Fixture(cfg).run()
        finally:
            for _, wr, _ in active:
                wr.close()


def endpoint_inventory():
    return (f"$u=@(Get-NetUDPEndpoint -LocalPort {UDP} -ErrorAction SilentlyContinue); "
            f"$t=@(Get-NetTCPConnection -LocalPort {TCP} -State Listen -ErrorAction SilentlyContinue); ")


def verify_clean(ps, index, folder, rule):
    directory = str(PureWindowsPath(folder))
    script = (endpoint_inventory() +
              f"$d='{directory}'; $p=@(Get-CimInstance Win32_Process | Where-Object {{ "
              "($_.ExecutablePath -and $_.ExecutablePath.StartsWith($d+[char]92,[StringComparison]::OrdinalIgnoreCase)) "
              "-or ($_.Name -eq 'python.exe' -and $_.CommandLine -and $_.CommandLine.Contains($d.Replace([char]92,[char]47))) }); "
              f"$f=@(Get-NetFirewallRule -Name '{rule}-T','{rule}-U' -ErrorAction SilentlyContinue); "
              f"$s=@(Get-ScheduledTask -TaskName '{rule}*' -ErrorAction SilentlyContinue); "
              "@{folder=[int](Test-Path -LiteralPath $d);process=$p.Count;rules=$f.Count;tasks=$s.Count;tcp=$t.Count;udp=$u.Count} | ConvertTo-Json -Compress")
    observed = json.loads(ps(script, bool(index)))
    zeros = dict.fromkeys(('folder', 'process', 'rules', 'tasks', 'tcp', 'udp'), 0)
    require(observed == zeros, f'{NAMES[index]} cleanup readback: {observed}')
    print('QA_NUMERIC_CLEAN', NAMES[index], json.dumps(observed, sort_keys=True), flush=True)


async def coordinate(archive):
    require((os.environ.get('RTC_TRIAL_PEER_NAME'), os.environ.get('RTC_TRIAL_PEER_IP')) == (NAMES[1], IPS[1]),
            'set both exact approved QA peer variables')
    from stage_pair_trial import BASE, REMOTE, HOST, PEER, PEER_NAME, DEST, SSH_OPTS, ps, upload
    require(os.environ['COMPUTERNAME'].lower() == NAMES[0] and (HOST, PEER, PEER_NAME) == (*IPS, NAMES[1]),
            'only the approved QA pair is supported')
    require(await asyncio.to_thread(ps, '$env:COMPUTERNAME', True) == NAMES[1].upper(), 'unexpected SSH host identity')
    require(archive.name == ARCHIVE and digest(archive) == PIN, 'unexpected candidate ZIP')
    for i in range(2):
        preflight = (endpoint_inventory() +
                     f"$old=@(Get-NetUDPEndpoint -LocalPort {DEFAULT_UDP} -ErrorAction SilentlyContinue); "
                     "if($u.Count -or $t.Count){throw 'QA port already in use'}; "
                     f"$ip=@(Get-NetIPAddress -AddressFamily IPv4 -IPAddress {IPS[i]} -ErrorAction SilentlyContinue); "
                     "if($ip.Count -ne 1 -or $ip[0].PrefixLength -ne 24){throw 'unexpected QA adapter'}; "
                     "Write-Output $old.Count")
        old = int(await asyncio.to_thread(ps, preflight, bool(i)))
        print('QA_PREFLIGHT', NAMES[i], f'default_udp_sockets={old} qa_tcp={TCP} qa_udp={UDP}', flush=True)
    tag = 'lan9-' + secrets.token_hex(4)
    local = BASE.resolve() / tag
    folders = (local.as_posix(), REMOTE + '/' + tag)
    rule = 'Hermes-Rtc-Verify-' + tag
    owned = []
    agents = []
    helper = Path(__file__).resolve()
    pw = f'{secrets.randbelow(1000000):06d}'
    wrong = f'{(int(pw)+1)%1000000:06d}'
    print('QA_NUMERIC_RUN', tag, 'sha256=' + PIN, flush=True)

    async def action(i, *words):
        pipe = agents[i].stdin
        pipe.write((' '.join(words) + chr(10)).encode('ascii'))
        await pipe.drain()

    async def event(i, *want):
        line = await asyncio.wait_for(agents[i].stdout.readline(), 16)
        parts = line.decode('ascii', errors='replace').split()
        require(parts[:len(want)] == list(want),
                f'{NAMES[i]}: expected {want[0]}, observed {parts[0] if parts else "EOF"}')
        return parts[len(want):]

    async def stats(i):
        return [int(x) for x in await exchange(i, 'QA_STATS')]

    async def exchange(i, verb, *words):
        await action(i, verb, *words)
        return await event(i, 'QA_ROUNDTRIPS' if verb == 'QA_STREAMS' else verb)

    async def connect(ctrl, host, password):
        await action(ctrl, 'CONNECT', codes[host], password)
        require(await event(ctrl, 'QA_RESOLVED') == [IPS[host], str(TCP)], 'wrong LAN discovery route')

    def metadata(i):
        return [codes[i], pins[i], base64.b64encode(NAMES[i].encode('ascii')).decode('ascii')]

    async def prompt(ctrl, host):
        (value, serial), (other, other_serial) = await asyncio.gather(event(host, 'REQUEST'), event(ctrl, 'VERIFY'))
        require(value == other and re.fullmatch(r'[A-Z2-7]{25}[AEIMQUY4]', value) and
                all(re.fullmatch(r'[1-9][0-9]{0,9}', n) for n in (serial, other_serial)), 'comparison or request ID mismatch')
        return value, serial, other_serial

    async def exercise(ctrl, host, initiator, before):
        hosted, viewed = await asyncio.gather(event(host, 'HOST'), event(ctrl, 'VIEW'))
        ports = viewed[:3]
        require(hosted == metadata(ctrl) and viewed[3:] == metadata(host), 'session identity mismatch')
        require(len(set(ports)) == 3 and all(p.isascii() and p.isdigit() and 1 <= int(p) <= 65535 for p in ports),
                'invalid viewer ports')
        channels = ['http', 'input', 'cursor']
        require(await exchange(ctrl, 'QA_STREAMS', *ports) == channels, 'unexpected roundtrip result')
        opened = [a + b for a, b in zip(before, [1, 1, 0] * 3, strict=True)]
        require(await stats(host) == opened, 'expected one verified open per stream')
        await action(initiator, 'END')
        await asyncio.gather(event(ctrl, 'CLOSED'), event(host, 'CLOSED'))
        require(await exchange(ctrl, 'QA_REVOKED') == channels, 'revocation readback missing')
        closed = [a+1 for a in before]
        async with asyncio.timeout(8):
            while (current := await stats(host)) != closed:
                require(all(a <= b <= c for a, b, c in zip(opened, current, closed, strict=True)), 'unexpected stream counts')
                await asyncio.sleep(.05)
        return closed

    try:
        local.mkdir(parents=True, exist_ok=False)
        owned.append(0)
        with zipfile.ZipFile(archive) as z:
            require(len(z.infolist()) == 201, 'unexpected entry count')
            z.extractall(local)
        shutil.copyfile(helper, local / APP / helper.name)
        remote = folders[1]
        require(await asyncio.to_thread(ps, f"New-Item -ItemType Directory -Path '{remote}' | Out-Null; 'CREATED'", True)
                == 'CREATED', 'remote stage not created')
        owned.append(1)
        await asyncio.to_thread(upload, [archive, helper], remote)
        await asyncio.to_thread(ps, f"if((Get-FileHash -Algorithm SHA256 -LiteralPath '{remote}/{archive.name}').Hash -ne '{PIN}'){{throw 'candidate checksum'}}; "
                                    f"Expand-Archive -LiteralPath '{remote}/{archive.name}' -DestinationPath '{remote}'; "
                                    f"Move-Item -LiteralPath '{remote}/{helper.name}' -Destination '{remote}/{APP}/{helper.name}'", True)
        expected = [digest(local / APP / f) for f in (*FILES, helper.name)]
        remote_hashes = '; '.join(f"(Get-FileHash -Algorithm SHA256 -LiteralPath '{remote}/{APP}/{f}').Hash" for f in (*FILES, helper.name))
        require((await asyncio.to_thread(ps, remote_hashes, True)).lower().split() == expected, 'staged runtime/broker/module/fixture hash mismatch')
        require(expected[-1] == digest(helper), 'local fixture checksum mismatch')
        print('QA_ARCHIVES_MATCH entries=201 staged_assets=' + str(len(expected)), flush=True)

        for i, folder in enumerate(folders):
            directory = folder + '/' + APP
            exe = str(PureWindowsPath(directory) / 'runtime/python.exe')
            broker = str(PureWindowsPath(directory) / 'rtc-lan-auth9.exe')
            script = directory + '/' + helper.name
            base = f'-Direction Inbound -Action Allow -Profile Any -RemoteAddress {IPS[1-i]}'
            await asyncio.to_thread(ps, f"New-NetFirewallRule -Name '{rule}-T' -DisplayName '{rule}-T' {base} -Program '{broker}' -LocalAddress {IPS[i]} -LocalPort {TCP} -Protocol TCP | Out-Null; "
                                        f"New-NetFirewallRule -Name '{rule}-U' -DisplayName '{rule}-U' {base} -Program '{exe}' -LocalAddress 192.168.6.255 -LocalPort {UDP} -Protocol UDP | Out-Null", bool(i))
            args = [exe, '-I', '-B', script, '--worker', str(i)]
            if i:
                body = f"& '{exe}' -I -B '{script}' --worker {i}; exit $LASTEXITCODE"
                args = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                        base64.b64encode(body.encode('utf-16-le')).decode('ascii')]
            agents.append(await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE))
        codes = [(await event(i, 'QA_CODE'))[0] for i in range(2)]
        pins = [v[0] for v in await asyncio.gather(event(0, 'READY'), event(1, 'READY'))]
        require(len(set(codes)) == len(set(pins)) == 2 and all(re.fullmatch(r'[0-9]{9}', c) for c in codes) and
                all(re.fullmatch(r'[0-9a-f]{64}', p) for p in pins), 'invalid or non-distinct QA identities')
        print('QA_NUMERIC_READY distinct_nine_digit_codes=2 distinct_pins=2 existing_peers=0', flush=True)

        for i in range(2):
            await action(i, 'PASSWORD', pw)
        await asyncio.gather(event(0, 'QA_PASSWORD_READY'), event(1, 'QA_PASSWORD_READY'))
        for ctrl, host in ((0, 1), (1, 0)):
            roles = f'controller={NAMES[ctrl]} host={NAMES[host]}'
            zero = [0] * 9
            await connect(ctrl, host, wrong)
            require(await event(ctrl, 'ERROR') == ['NOT_ADMITTED'], 'wrong fixture password not rejected')
            await event(ctrl, 'CLOSED')
            require(await stats(host) == zero, 'wrong password opened downstream')
            print('QA_NUMERIC_DENIAL', roles, 'wrong_password downstream_opens=0', flush=True)
            await connect(ctrl, host, pw)
            after_password = await exercise(ctrl, host, host, zero)
            print('QA_NUMERIC_PASS', roles, 'mode=password http=1 input=1 cursor=1 revoked=3', flush=True)
            await connect(ctrl, host, '-')
            _, serial, _ = await prompt(ctrl, host)
            require(await stats(host) == after_password, 'pending approval opened downstream')
            await action(host, 'REJECT', serial)
            await event(host, 'CLOSED')
            require(await event(ctrl, 'ERROR') == ['NOT_ADMITTED'], 'rejection did not deny controller')
            await event(ctrl, 'CLOSED')
            require(await stats(host) == after_password, 'rejected approval opened downstream')
            print('QA_NUMERIC_DENIAL', roles, 'approval_rejected downstream_opens=0', flush=True)
            await connect(ctrl, host, '-')
            value, serial, other_serial = await prompt(ctrl, host)
            require(await stats(host) == after_password, 'pending comparison opened downstream')
            await action(host, 'CONFIRM', serial, value)
            await action(ctrl, 'CONFIRM', other_serial, value)
            await exercise(ctrl, host, ctrl, after_password)
            print('QA_NUMERIC_PASS', roles, 'mode=approval http=1 input=1 cursor=1 revoked=3', flush=True)
        for i in range(2):
            await action(i, 'QUIT')
        require(await asyncio.gather(*(asyncio.wait_for(p.wait(), 8) for p in agents)) == [0, 0], 'worker exit failed')
    finally:
        for p in agents:
            if p.returncode is None:
                p.stdin.close()
                with suppress(TimeoutError):
                    await asyncio.wait_for(p.wait(), 10)
        errors = []
        for i in reversed(owned):
            folder = folders[i]
            # Close the exact temporary rule names first, even if folder removal fails.
            cleanup = (f"$rules=@(Get-NetFirewallRule -Name '{rule}-T','{rule}-U' -ErrorAction SilentlyContinue); "
                       "if($rules.Count){$rules | Remove-NetFirewallRule}; "
                       f"$d='{folder}'; if(Test-Path -LiteralPath $d){{ "
                       "for($n=0;$n -lt 8;$n++){try{Remove-Item -Recurse -Force -LiteralPath $d;break} "
                       "catch{if($n -eq 7){throw}; Start-Sleep -Milliseconds 300}}}; 'REMOVED'")
            try:
                require(await asyncio.to_thread(ps, cleanup, bool(i)) == 'REMOVED', 'missing cleanup receipt')
            except Exception as exc:
                errors.append(f'{NAMES[i]} removal: {type(exc).__name__}')
            try:
                await asyncio.to_thread(verify_clean, ps, i, folder, rule)
            except Exception as exc:
                errors.append(f'{NAMES[i]} readback: {exc}')
        require(not errors, '; '.join(errors))
    print('QA_NUMERIC_COMPLETE sessions=4 streams=12 denials=4 cleanup=2', flush=True)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        asyncio.run(worker(int(sys.argv[2])))
    elif len(sys.argv) == 2:
        asyncio.run(coordinate(Path(sys.argv[1]).resolve(strict=True)))
    else:
        raise SystemExit('usage: probe_lan_numeric_pair.py PINNED_ZIP')