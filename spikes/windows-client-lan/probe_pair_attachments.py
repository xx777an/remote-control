"""Two physical QA PCs, production mTLS with synthetic application data only."""
import argparse
import asyncio
import base64
from contextlib import AsyncExitStack, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import threading

PINNED_ZIP = '7fc387eed0e4848f6efc197d3e937891c73621533835fdba3a283f5de841e04f'
APP = 'RemoteClientLanTrial'
NODES = {'xj-f': ('192.168.6.2', '192.168.6.146'),
         '126k-47lp': ('192.168.6.146', '192.168.6.2')}
CLEAN = 'stage=False processes=0 listeners=0 rules=0 tasks=0'


def validate_scope(machine, addr, peer, tag):
    if NODES.get(machine.casefold()) != (addr, peer) or not re.fullmatch(r'lan-[0-9a-f]{8}', tag):
        raise ValueError('not the scoped replacement pair and run tag')


class ControlFault:
    """Capture only the worker-owned outgoing control stream, not attachment dials."""

    def __init__(self, backend, endpoint, abort):
        self.backend, self.endpoint, self.abort = backend, endpoint, abort
        self.original_dial = backend.dial
        self.control = None

    async def dial(self, peer):
        lease = self.backend.lease
        is_control = lease and not lease.incoming and lease.task is asyncio.current_task()
        reader, writer = await self.original_dial(peer)
        if is_control:
            self.control = (lease, writer)
        return reader, writer

    def trip(self, lease):
        if self.control is None or self.control[0] is not lease or self.backend.lease is not lease or lease.closed:
            raise RuntimeError('no current test control stream to interrupt')
        writer = self.control[1]
        if writer.is_closing() or writer.get_extra_info('peername') != self.endpoint or not writer.get_extra_info('ssl_object'):
            raise RuntimeError('test control stream not active on the verified TLS endpoint')
        self.control = None
        self.abort(writer)


async def worker(role, *, abrupt=False):
    root = Path(__file__).resolve().parent
    base = Path(os.environ['LOCALAPPDATA']).resolve() / 'HermesRtcTrial'
    if root.name != APP or root.parent.parent != base:
        raise RuntimeError('worker must be staged in a disposable run directory')
    device = root / 'device'
    initial = json.loads((device / 'config.json').read_text(encoding='ascii'))
    peer_code, peer = next(iter(initial['peers'].items()))
    validate_scope(os.environ['COMPUTERNAME'], initial['listen']['address'], peer['address'], root.parent.name)
    if len(initial['peers']) != 1 or any(initial.get(k) is not False for k in ('clipboard', 'audio', 'drop')):
        raise RuntimeError('base config must be scoped with no active attachments')
    sys.path.insert(0, str(root))
    import lan_backend as lan
    from probe_lan_attachments import (RELAY, LOOPBACK, DROP_BODY, DROP_POINT, ClipboardFixture,
                                       DropFixture, closed_stream, close_writer, refused, require, synthetic_opus)

    inbox = root / 'qa-files'
    inbox.mkdir()
    events = asyncio.Queue()
    commands = asyncio.Queue(maxsize=1)
    threading.Thread(target=lan.read_commands, args=(asyncio.get_running_loop(), commands), daemon=True).start()

    async def command(expected):
        received = await commands.get()
        require(received == [expected], 'unexpected coordinator command (or EOF)')

    async with asyncio.timeout(68), AsyncExitStack() as cleanup:
        peers = {}
        src_live = {key: asyncio.Event() for key in RELAY}
        src_closed = {key: asyncio.Event() for key in RELAY}
        source_tasks = set()
        source_ports = []
        for key, (request, response) in RELAY.items():
            async def echo(rd, wr, key=key, request=request, response=response):
                try:
                    require(await rd.readexactly(len(request)) == request, key + ' request mismatch')
                    await lan.send(wr, response)
                    src_live[key].set()
                    await closed_stream(rd, key + ' source')
                    src_closed[key].set()
                finally:
                    await close_writer(wr)

            def accept(rd, wr, echo=echo):
                source_tasks.add(asyncio.create_task(echo(rd, wr)))

            srv = await cleanup.enter_async_context(await asyncio.start_server(accept, LOOPBACK, 0))
            peers[key] = srv.sockets[0].getsockname()[1]
            source_ports.append(peers[key])
        async def finish_sources():
            for task in source_tasks:
                if not task.done():
                    task.cancel()
            failures = await asyncio.gather(*source_tasks, return_exceptions=True)
            require(not any(isinstance(e, Exception) for e in failures), 'fixture source error')
        cleanup.push_async_callback(finish_sources)

        config = device / 'qa-six.json'
        with config.open('x', encoding='ascii') as f:
            json.dump(dict(initial, channels=peers, clipboard=True, audio=True, drop=True), f)
        backend = lan.Backend(lan.load_config(config))
        cfg = backend.cfg
        backend.event = lambda *words: events.put_nowait(words)
        fault = None
        if abrupt and role == 'controller':
            fault = ControlFault(backend, (peer['address'], peer['port']), lan.abort)
            backend.dial = fault.dial
        cl = ClipboardFixture(0 if role == 'host' else 1)
        import clipboard_file_session as clip
        clip.ClipboardSTA = lambda *_: cl
        audio = cfg.audio.module
        opus = synthetic_opus(cfg.audio.audio_encoder)
        audio_live, audio_stop = asyncio.Event(), asyncio.Event()

        async def send_opus(_, wr, valid):
            try:
                require(valid(), 'audio has no active authorization')
                await lan.send(wr, opus)
                audio_live.set()
                await asyncio.Future()
            finally:
                audio_stop.set()

        async def play_opus(_, rd, _status, _control):
            try:
                require(await rd.readexactly(len(opus)) == opus, 'Opus mismatch')
                audio_live.set()
                await closed_stream(rd, 'Opus player')
            finally:
                audio_stop.set()
        audio.host, audio.play_stream = send_opus, play_opus
        cfg.audio.control = root / 'unused-volume'
        cfg.audio.windows = False
        drop = DropFixture(inbox, cfg.drop.module)
        if role == 'host':
            async def resolve(_helper, point):
                require(point == DROP_POINT, 'drop point mismatch')
                return drop.inbox
            cfg.drop.module.resolve_on_host = resolve
        else:
            drop.install()
            cfg.drop.mailbox = drop.mailbox

        await cleanup.enter_async_context(await asyncio.start_server(
            backend.incoming, *cfg.listen, ssl=cfg.contexts[1], ssl_handshake_timeout=lan.TIMEOUT,
            ssl_shutdown_timeout=1))
        async def stop_backend():
            backend.end()
            if backend.lease:
                await asyncio.gather(backend.lease.task, return_exceptions=True)
        cleanup.push_async_callback(stop_backend)
        print('QA_READY', role, flush=True)
        await command('START')
        sockets = {}
        if role == 'host':
            backend.command(['PASSWORD', f'{secrets.randbelow(1000000):06d}'])
            print('QA_ARMED', flush=True)
            require(await events.get() == ('REQUEST', peer_code), 'approval request missing')
            require(not cl.seeded and not audio_live.is_set() and not any(x.is_set() for x in src_live.values()),
                    'media before approval')
            backend.command(['ACCEPT'])
            require(await events.get() == ('HOST',), 'host grant missing')
            await command('VERIFY')
            await asyncio.gather(*(ev.wait() for ev in src_live.values()))
            part = list(drop.inbox.glob('.rtc-drop-*.part'))
            require(len(part) == 1 and part[0].stat().st_size == drop.chunk and
                    not (drop.inbox / drop.interrupted.name).exists(), 'partial staging not verified on host')
            require((drop.inbox / drop.completed.name).read_bytes() == DROP_BODY, 'host file mismatch')
        else:
            backend.command(['CONNECT', peer_code, '-'])
            view = await events.get()
            require(len(view) == 4 and view[0] == 'VIEW', 'viewer attachment ports missing')
            for (key, (request, response)), port in zip(RELAY.items(), map(int, view[1:])):
                rd, wr = await asyncio.open_connection(LOOPBACK, port)
                cleanup.push_async_callback(close_writer, wr)
                await lan.send(wr, request)
                require(await rd.readexactly(len(response)) == response, key + ' response mismatch')
                sockets[key] = (rd, port)
            while not (drop.mailbox / 'ready').is_file():
                await asyncio.sleep(.02)
            drop.offer(drop.completed)
            await drop.copied.wait()
            drop.offer(drop.interrupted)
            await drop.blocked.wait()
        await asyncio.gather(cl.applied.wait(), audio_live.wait())
        lease = backend.lease
        require(lease and sorted(lease.children.values()) == list(range(6)), 'six live children missing')
        require(not cl.stopped.is_set() and not audio_stop.is_set() and not any(x.is_set() for x in src_closed.values()),
                'premature attachment shutdown')
        print('QA_ALL_SIX_LIVE', role, flush=True)
        if fault:
            await command('BREAK_CONTROL')
            fault.trip(lease)
            print('QA_CONTROL_INTERRUPTED controller', flush=True)
        elif role == 'host' and not abrupt:
            await command('END')
            backend.command(['END'])
        require(await events.get() == ('CLOSED',), 'session close event missing')
        require(lease.closed and lease.token is None and not lease.children and backend.lease is None,
                'revoked grant retained')
        require(cl.stopped.is_set() and audio_stop.is_set(), 'auxiliary stop missing')
        if role == 'host':
            await asyncio.gather(*(ev.wait() for ev in src_closed.values()))
            slot = lease.drop_slot
            require(slot is not None and all(getattr(slot, name) is None
                    for name in ('batch', 'expiry', 'offer', 'result', 'deadline')), 'resume state retained')
            require({p.name for p in drop.inbox.iterdir()} == {drop.completed.name} and
                    (drop.inbox / drop.completed.name).read_bytes() == DROP_BODY, 'drop cleanup mismatch')
        else:
            await asyncio.gather(*(closed_stream(rd, key) for key, (rd, _) in sockets.items()))
            await asyncio.gather(*(refused(port) for _, port in sockets.values()))
            require(drop.stopped.is_set() and not list(drop.mailbox.iterdir()) and
                    drop.completed.read_bytes() == DROP_BODY and drop.interrupted.read_bytes() == drop.partial * 2,
                    'mailbox or source cleanup mismatch')
        print('QA_REVOKED', role, flush=True)
        await command('QUIT')
    await asyncio.gather(*(refused(port) for port in source_ports))
    print('QA_WORKER_CLOSED', role, flush=True)


async def pair_run(host_index, *, abrupt=False):
    from stage_pair_trial import DEST, HOST, PEER, PEER_NAME, SSH_OPTS, ps, stage, upload
    from clean_pair_trial import recover
    validate_scope('xj-f', HOST, PEER, 'lan-00000000')
    if PEER_NAME != '126k-47lp' or os.environ['COMPUTERNAME'].casefold() != 'xj-f':
        raise ValueError('requires the scoped replacement pair')
    archive = Path(os.environ['RTC_TRIAL_ARCHIVE']).resolve(strict=True)
    with archive.open('rb') as f:
        require_hash = hashlib.file_digest(f, 'sha256').hexdigest()
    if require_hash != PINNED_ZIP:
        raise ValueError('unverified candidate archive')
    info, agents = {}, []
    labels = ('xj-f', PEER_NAME)
    roles = ['controller', 'controller']
    roles[host_index] = 'host'

    async def send(i, text):
        stream = agents[i].stdin
        stream.write(text.encode('ascii') + bytes([10]))
        await stream.drain()

    async def expect(i, text):
        async with asyncio.timeout(32):
            while line := await agents[i].stdout.readline():
                line = line.decode('utf-8', errors='replace').strip()
                print(labels[i], line, flush=True)
                if line == text:
                    return
        raise RuntimeError(f'{labels[i]} missing {text}')

    def remember(data):
        info.update(data)
        print(json.dumps(info), flush=True)

    try:
        await asyncio.to_thread(stage, two_way=True, unified=True, on_prepared=remember)
        paths = [Path(info['local']).as_posix(), info['remote']]
        files = [Path(__file__), Path(__file__).with_name('probe_lan_attachments.py')]
        for f in files:
            shutil.copy2(f, paths[0])
        await asyncio.to_thread(upload, files, paths[1])
        for side, (path, addr, peer, port_key) in enumerate(zip(paths, (HOST, PEER), (PEER, HOST), ('port', 'remote_port'))):
            exe = Path(path + '/runtime/python.exe')
            rule = 'Hermes-Rtc-Verify-' + info['tag']
            for f in files:
                observed = await asyncio.to_thread(ps, f"(Get-FileHash -Algorithm SHA256 -LiteralPath '{path}/{f.name}').Hash", bool(side))
                if observed.lower() != hashlib.sha256(f.read_bytes()).hexdigest():
                    raise RuntimeError('worker code readback mismatch')
            await asyncio.to_thread(ps, f"New-NetFirewallRule -Name '{rule}' -DisplayName '{rule}' -Direction Inbound "
                f"-Action Allow -Program '{exe}' -Protocol TCP -LocalPort {int(info[port_key])} -LocalAddress '{addr}' "
                f"-RemoteAddress '{peer}' -Profile Any | Out-Null", bool(side))
            script = path + '/' + Path(__file__).name
            flags = ['--abrupt'] if abrupt else []
            cmd = [str(exe), '-I', '-B', script, '--worker', roles[side], *flags]
            if side:
                body = f"& '{exe}' -I -B '{script}' --worker {roles[side]} {' '.join(flags)}; exit $LASTEXITCODE"
                cmd = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                       base64.b64encode(body.encode('utf-16-le')).decode('ascii')]
            agents.append(await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE,
                          stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT))
        host, ctrl = host_index, 1 - host_index
        await asyncio.gather(*(expect(i, f'QA_READY {role}') for i, role in enumerate(roles)))
        await send(host, 'START')
        await expect(host, 'QA_ARMED')
        await send(ctrl, 'START')
        await expect(ctrl, 'QA_ALL_SIX_LIVE controller')
        await send(host, 'VERIFY')
        await expect(host, 'QA_ALL_SIX_LIVE host')
        if abrupt:
            await send(ctrl, 'BREAK_CONTROL')
            await expect(ctrl, 'QA_CONTROL_INTERRUPTED controller')
        else:
            await send(host, 'END')
        await asyncio.gather(*(expect(i, f'QA_REVOKED {role}') for i, role in enumerate(roles)))
        await asyncio.gather(*(send(i, 'QUIT') for i in range(2)))
        await asyncio.gather(*(expect(i, f'QA_WORKER_CLOSED {role}') for i, role in enumerate(roles)))
        if await asyncio.wait_for(asyncio.gather(*(p.wait() for p in agents)), 10) != [0, 0]:
            raise RuntimeError('worker exit failed')
    finally:
        for i, proc in enumerate(agents):
            if proc.returncode is None:
                with suppress(OSError, RuntimeError):
                    await send(i, 'QUIT')
                with suppress(TimeoutError):
                    await asyncio.wait_for(proc.communicate(), 5)
        if info:
            results = await asyncio.gather(*(asyncio.to_thread(recover, i, info) for i in (False, True)),
                                           return_exceptions=True)
            for label, result in zip(labels, results):
                print('QA_PAIR_CLEAN', label, result, flush=True)
            if results != [CLEAN, CLEAN]:
                raise RuntimeError('scoped joint test cleanup incomplete')
        for proc in agents:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    print('QA_PAIR_SIX_PASS', 'host=' + labels[host_index], 'controller=' + labels[1 - host_index],
          'end=' + ('abrupt-control' if abrupt else 'host-end'), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--host', choices=tuple(NODES))
    mode.add_argument('--worker', choices=('host', 'controller'), help=argparse.SUPPRESS)
    parser.add_argument('--abrupt', action='store_true', help='interrupt only the test TLS control stream')
    args = parser.parse_args()
    if args.worker:
        asyncio.run(worker(args.worker, abrupt=args.abrupt))
    else:
        asyncio.run(pair_run(tuple(NODES).index(args.host), abrupt=args.abrupt))


if __name__ == '__main__':
    main()
