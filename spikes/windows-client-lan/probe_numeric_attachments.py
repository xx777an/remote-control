"""QA only: exercise six packaged attachments through one real numeric lease."""
import argparse
import asyncio
from contextlib import AsyncExitStack, suppress
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import zipfile

# The packaged isolated interpreter omits the QA script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_lan_attachments import (ClipboardFixture, DROP_BODY, DROP_POINT, DropFixture,
                                  LOOPBACK, PACKAGE, RELAY, close_writer, closed_stream,
                                  refused, require, synthetic_opus)

SHA = '221fbd0b8b1f461d8769afcef472f47dbc14bfad5276d5b08ab74805b8221bf8'
NAMES = (*RELAY, 'clipboard', 'audio', 'drop')
LABELS = ('controlled fixture', 'controller fixture')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def journal(root, role, event, **fields):
    with (root / f'{role}.jsonl').open('a', encoding='ascii') as stream:
        print(json.dumps(dict(role=role, event=event, ns=time.monotonic_ns(), **fields)), file=stream)


def trace(root):
    rows = [json.loads(line) for name in ('driver', '0', '1')
            for line in (root / (name + '.jsonl')).read_text(encoding='ascii').splitlines()]
    return sorted(rows, key=lambda row: row['ns'])


def safe_processes_only(allowed):
    allowed = {os.path.normcase(str(path)) for path in allowed}
    prefixes = tuple(subprocess.list2cmdline([path]) for path in allowed)
    def audit(name, args):
        if name in ('subprocess.Popen', 'os.system', 'os.startfile'):
            require(name == 'subprocess.Popen', 'fixture blocked a non-Popen launch')
            if args[0] is not None:
                matches = os.path.normcase(os.fsdecode(args[0])) in allowed
            else:
                cmdline = os.path.normcase(args[1])
                matches = any(cmdline == p or cmdline.startswith(p + ' ') for p in prefixes)
            require(matches, 'fixture blocked an unexpected child process')
    sys.addaudithook(audit)


async def sidecar(bundle, root, role, settings):
    import lan_backend as lan
    import lan_discovery as discovery
    from lan_auto_identity import operator, write_private
    from lan_numeric_backend import NumericBackend
    from lan_numeric_ipc import BrokerPipe

    def record(event, **fields):
        journal(root, role, event, **fields)

    safe_processes_only((bundle / 'rtc-lan-auth9.exe',))
    cfg = json.loads(settings.read_bytes())
    require(settings.is_relative_to(root) and cfg['numeric'] is True and
            cfg['listen'] == {'address': LOOPBACK, 'port': 0}, 'isolated numeric profile required')
    cfg.update(channels=json.loads(os.environ['QA_SOURCES']), clipboard=True, audio=True, drop=True)
    test_settings = settings.with_name('listen9-fixture.json')
    write_private(test_settings, json.dumps(cfg).encode('ascii'), operator())
    cfg = lan.load_config(test_settings)
    require(not cfg.engine and all((cfg.numeric, cfg.audio, cfg.clipboard, cfg.drop)), 'fixture config')
    cfg.audio.control = root / 'unused-audio-control' if role == 1 else None
    cfg.audio.windows = False
    cfg.drop.mailbox = root / 'mailbox' if role == 1 else None

    async def start(*, code, address, port):
        require(address == LOOPBACK, 'non-loopback discovery bind')
        listener = await discovery.start(code=code, address=address, port=port, discovery_port=0)
        ip, udp = listener.get_extra_info('sockname')
        require(ip == LOOPBACK, 'discovery listener escaped loopback')
        record('endpoints', tcp=port, udp=udp)
        route = root / code
        route.write_text(str(udp), encoding='ascii')
        def close():
            listener.close()
            route.unlink(missing_ok=True)
        return SimpleNamespace(close=close)

    async def resolve(code, *, listen_address, timeout):
        require(listen_address == LOOPBACK and code.isascii() and code.isdigit() and len(code) == 9,
                'unexpected discovery request')
        udp = int((root / code).read_text(encoding='ascii'))
        result = await discovery.resolve(code, listen_address=listen_address, timeout=timeout,
                                         target=(LOOPBACK, udp))
        require(result and result[0] == LOOPBACK, 'unexpected discovery result')
        return result

    cfg.discovery = SimpleNamespace(start=start, resolve=resolve)
    backend = NumericBackend(cfg)
    run_go = BrokerPipe.start
    go_send, go_receive = BrokerPipe.send, BrokerPipe.receive
    go_child = None

    async def observe_go(executable, *args):
        nonlocal go_child
        pipe = await run_go(executable, *args)
        go_child = pipe.process
        record('go_started', pid=go_child.pid)
        return pipe

    async def observe_send(pipe, op, **fields):
        if op in ('attach', 'bridge'):
            record(op, **{k: fields[k] for k in ('generation', 'id', 'type', 'port') if k in fields})
        await go_send(pipe, op, **fields)

    async def observe_receive(pipe):
        msg = await go_receive(pipe)
        if msg['event'] in ('offer', 'attach_failed'):
            record(msg['event'], **{k: msg[k] for k in ('generation', 'id', 'type') if k in msg})
        return msg

    BrokerPipe.start = staticmethod(observe_go)
    BrokerPipe.send, BrokerPipe.receive = observe_send, observe_receive
    original_event = backend.event
    lease = None

    def event(name, *tokens):
        nonlocal lease
        if name in ('HOST_PREPARE', 'VIEW_PREPARE'):
            lease = backend.lease
        if name == 'CLOSED':
            slot = lease.drop_slot
            record('lease_retired', closed=lease.closed, grant_cleared=lease.token is None,
                   children=len(lease.children), backend_empty=backend.lease is None,
                   drop_slot_cleared=slot is None or all(getattr(slot, field) is None for field in
                                ('batch', 'expiry', 'offer', 'result', 'deadline')))
        record(name, **({'generation': tokens[0]} if name != 'READY' else {}))
        original_event(name, *tokens)

    backend.event = event

    import clipboard_file_session as clip
    original_verify = clip.clip.verify_peer
    original_sta = ClipboardFixture

    class STA(original_sta):
        async def call(self, operation, *args):
            value = await super().call(operation, *args)
            if operation == 'apply':
                record('clipboard_matched')
            return value

        async def close(self):
            await super().close()
            record('clipboard_stopped')

    def sta(_images, _read):
        record('clipboard_started')
        return STA(role)

    def verify(writer, expected):
        try:
            original_verify(writer, expected)
        except ssl.SSLError as exc:
            record('clipboard_rejected', ssl_object=writer.get_extra_info('ssl_object') is not None,
                   peer=writer.get_extra_info('peername')[0], reason=exc.args[0])
            raise

    clip.ClipboardSTA, clip.clip.verify_peer = sta, verify
    opus = (root / 'synthetic.opus').read_bytes()

    async def send_opus(_, writer, valid):
        require(role == 0 and valid(), 'audio outside committed host lease')
        record('audio_started')
        try:
            await lan.send(writer, opus)
            await asyncio.Future()
        finally:
            record('audio_stopped')

    async def receive_opus(_, reader, _status, _control):
        require(role == 1, 'audio outside controller')
        record('audio_started')
        try:
            require(await reader.readexactly(len(opus)) == opus, 'Opus bytes differ')
            record('audio_matched', bytes=len(opus), sha256=hashlib.sha256(opus).hexdigest())
            await closed_stream(reader, 'audio')
        finally:
            record('audio_stopped')

    cfg.audio.module.host, cfg.audio.module.play_stream = send_opus, receive_opus
    drop = cfg.drop.module
    send, watch = drop.send, drop.watch_mailbox

    async def resolve_drop(_helper, point):
        require(role == 0 and point == DROP_POINT, 'unexpected destination')
        record('drop_resolve')
        return root / 'destination'

    async def send_chunk(writer, message):
        if role == 1 and message[0] == 'data' and message[3] == drop.wire.CHUNK:
            require(message[4] == (root / 'interrupted.bin').read_bytes()[:drop.wire.CHUNK], 'incorrect second chunk')
            record('drop_second_chunk_held')
            try:
                await asyncio.Future()
            finally:
                record('drop_sender_stopped')
        await send(writer, message)

    async def observe_mailbox(mailbox, _status, transfer):
        require(role == 1 and mailbox == root / 'mailbox', 'unexpected mailbox')
        def receipt(status):
            record('drop_receipt', status=status)
        await watch(mailbox, receipt, transfer)

    drop.resolve_on_host, drop.send, drop.watch_mailbox = resolve_drop, send_chunk, observe_mailbox

    async def observe_live():
        last = None
        while True:
            active = backend.lease
            if active:
                state = (active.generation, active.phase, active.published, sorted(active.children.values()))
                if state != last:
                    record('slots', generation=state[0], phase=state[1], published=state[2], slots=state[3])
                last = state
            await asyncio.sleep(.005)

    observer = asyncio.create_task(observe_live())
    try:
        await backend.run()
        require(go_child is not None and go_child.returncode == 0, 'Go broker did not exit cleanly')
        record('go_exited', pid=go_child.pid, code=go_child.returncode)
    finally:
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)


async def until(check, label, *, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        await asyncio.sleep(.02)
    raise RuntimeError('missing evidence: ' + label)


async def driver(bundle, root):
    sys.path.insert(0, str(bundle / 'features'))
    import rtc_drop_session
    from probe_numeric_bundle import LOOPBACK as numeric_loopback
    require(LOOPBACK == numeric_loopback, 'inconsistent fixture loopback')
    journal(root, 'driver', 'start')
    runtime = bundle / 'runtime/python.exe'
    ffmpeg = bundle / 'features/ffmpeg.exe'
    safe_processes_only((runtime, ffmpeg))
    opus = synthetic_opus(ffmpeg)
    (root / 'synthetic.opus').write_bytes(opus)
    drop = DropFixture(root, rtc_drop_session)
    sinks, children, readers, report = {}, [], {}, {}
    endpoints = set()
    errors = []
    live = {name: asyncio.Event() for name in RELAY}
    stopped = {name: asyncio.Event() for name in RELAY}
    opens = dict.fromkeys(RELAY, 0)

    async def send(proc, text):
        proc.stdin.write(text.encode('ascii') + bytes([10]))
        await proc.stdin.drain()

    async def event(proc, expected):
        raw = await asyncio.wait_for(proc.stdout.readline(), 10)
        words = raw.decode('ascii').split()
        require(words and words[0] == expected, 'expected UI receipt ' + expected +
                ', observed ' + (' '.join(words[:1] + (words[1:] if words[:1] == ['ERROR'] else [])) if words else 'EOF'))
        return words[1:]

    def seen(role, event, **fields):
        return [row for row in trace(root) if row['role'] == role and row['event'] == event
                and all(row.get(key) == value for key, value in fields.items())]

    proc_env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('RTC_', 'RTC9_', 'PYTHON'))}
    proc_env.update({k: str(root) for k in ('TMP', 'TEMP', 'TMPDIR', 'LOCALAPPDATA', 'APPDATA')})

    async with AsyncExitStack() as stack:
        try:
            for name, (request, response) in RELAY.items():
                async def exchange(rd, wr, name=name, req=request, reply=response):
                    opens[name] += 1
                    try:
                        require(await rd.readexactly(len(req)) == req, name + ' request mismatch')
                        wr.write(reply)
                        await wr.drain()
                        live[name].set()
                        await closed_stream(rd, name + ' upstream')
                        stopped[name].set()
                    except Exception as exc:
                        errors.append(f'{name}: {exc}')
                    finally:
                        await close_writer(wr)
                listener = await stack.enter_async_context(await asyncio.start_server(exchange, LOOPBACK, 0))
                sinks[name] = listener.sockets[0].getsockname()[1]
            endpoints.update(sinks.values())
            codes, pins = [], []
            for role, label in enumerate(LABELS):
                profile = root / str(role)
                profile.mkdir()
                command = [str(runtime), '-I', '-B', str(bundle / 'lan_auto_identity.py'), LOOPBACK,
                           str(profile), '--numeric']
                code, settings = subprocess.check_output(command, cwd=bundle, env=proc_env, timeout=10).decode('utf-8').splitlines()
                codes.append(code)
                proc = await asyncio.create_subprocess_exec(str(runtime), '-I', '-B', str(Path(__file__).resolve()),
                              '--sidecar', str(bundle), str(root), str(role), settings, cwd=bundle,
                              env=dict(proc_env, RTC_LAN_DEVICE_NAME=label, QA_SOURCES=json.dumps(sinks)),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                children.append(proc)
                pin, = await event(proc, 'READY')
                pins.append(pin)
            host, view = children
            require(len(set(codes)) == len(set(pins)) == 2 and all(len(c) == 9 and c.isascii() and c.isdigit() for c in codes),
                    'invalid scratch identities')
            endpoints.update(row['tcp'] for row in trace(root) if row['event'] == 'endpoints')
            await send(view, f'CONNECT 2 {codes[0]} -')
            hg, compare_host, host_serial = await event(host, 'REQUEST')
            vg, compare_view, view_serial = await event(view, 'VERIFY')
            require(int(hg) % 2 == 1 and vg == '2' and compare_host == compare_view and len(compare_host) == 26,
                    'numeric comparison mismatch')
            require(not any(opens.values()) and not list(drop.mailbox.iterdir()), 'activity before approval')
            require(not any(row['event'] in ('go_exited', 'offer', 'attach', 'audio_started', 'clipboard_started', 'drop_resolve')
                            for row in trace(root)), 'attachment activity before approval')
            await send(host, f'CONFIRM {hg} {host_serial} {compare_view}')
            await send(view, f'CONFIRM {vg} {view_serial} {compare_host}')
            require(await event(host, 'HOST_PREPARE') == [hg], 'host prepare generation')
            await send(host, f'HOST_READY {hg}')
            prepare = await event(view, 'VIEW_PREPARE')
            require(prepare[0] == vg and prepare[4:6] == [codes[0], pins[0]], 'view prepare identity')
            proxies = tuple(map(int, prepare[1:4]))
            endpoints.update(proxies)
            for name, port in zip(RELAY, proxies):
                rd, wr = await asyncio.open_connection(LOOPBACK, port)
                stack.push_async_callback(close_writer, wr)
                readers[name] = rd
                wr.write(RELAY[name][0])
                await wr.drain()
            await until(lambda: seen(1, 'slots', slots=[-1] * 3, published=False), 'three parked proxies')
            early = {'offer', 'attach', 'audio_started', 'clipboard_started', 'clipboard_rejected', 'drop_resolve'}
            require(not any(row['event'] in early for row in trace(root)) and not any(opens.values()) and
                    not list(drop.mailbox.iterdir()), 'worker access before final commit')
            journal(root, 'driver', 'pre_commit_quiet', parked=3)
            await send(view, f'VIEW_READY {vg}')
            require((await event(host, 'HOST'))[:3] == [hg, codes[1], pins[1]], 'host commit identity')
            require(await event(view, 'VIEW') == prepare, 'view commit identity/ports changed')
            async with asyncio.timeout(8):
                for name, rd in readers.items():
                    response = RELAY[name][1]
                    require(await rd.readexactly(len(response)) == response, name + ' response mismatch')
                    await live[name].wait()
                    report[name] = {'matched': True, 'request_bytes': len(RELAY[name][0]), 'response_bytes': len(response)}
                await until(lambda: seen(1, 'audio_matched'), 'synthetic Opus bytes')
                report['audio'] = {k: seen(1, 'audio_matched')[0][k] for k in ('sha256', 'bytes')}
                await until(lambda: (drop.mailbox / 'ready').is_file(), 'drop mailbox ready')
                drop.offer(drop.completed)
                await until(lambda: seen(1, 'drop_receipt', status='DROP_COPIED'), 'completed drop receipt')
                output = drop.inbox / drop.completed.name
                require(output.read_bytes() == DROP_BODY and drop.completed.read_bytes() == DROP_BODY, 'drop bytes differ')
                report['drop'] = {'bytes': len(DROP_BODY), 'sha256': digest(output)}
                drop.offer(drop.interrupted)
                await until(lambda: seen(1, 'drop_second_chunk_held'), 'second drop chunk barrier')
                parts = list(drop.inbox.glob('.rtc-drop-*.part'))
                # The receiver exclusively holds the part file; use its observed
                # size and the chunk-two barrier, not a competing read handle.
                require(len(parts) == 1 and parts[0].stat().st_size == drop.chunk and
                        not (drop.inbox / drop.interrupted.name).exists(), 'drop did not stage exactly one chunk')
                report['drop']['staged_bytes'] = drop.chunk
                await until(lambda: (seen(0, 'clipboard_matched') or seen(0, 'clipboard_rejected')) and
                                    (seen(1, 'clipboard_matched') or seen(1, 'clipboard_rejected')), 'clipboard data or rejection')
                wanted = list(range(6)) if all(seen(role, 'clipboard_matched') for role in (0, 1)) else [0, 1, 2, 4, 5]
                await until(lambda: seen(0, 'slots', slots=wanted, published=True), 'concurrent host slots')
            rows = trace(root)
            report['clipboard'] = dict(bidirectional_unicode=all(seen(r, 'clipboard_matched') for r in (0, 1)),
                 rejects=[{k: row[k] for k in ('role', 'ssl_object', 'reason')} for row in rows if row['event'] == 'clipboard_rejected'],
                 sta_starts=sum(row['event'] == 'clipboard_started' for row in rows))
            report['leased_attachment_types'] = sorted({NAMES[row['type']] for row in rows if row['role'] == 0 and row['event'] == 'offer'})
            require(report['leased_attachment_types'] == sorted(NAMES), 'expected Go offers for all six types')
            report['concurrent_host_slots'] = [NAMES[i] for i in wanted]
            require(opens == dict.fromkeys(RELAY, 1) and not any(s.is_set() for s in stopped.values()) and not errors,
                    'primary streams not held live through revoke barrier')
            require(not seen(0, 'audio_stopped') and not seen(1, 'audio_stopped') and not seen(1, 'drop_sender_stopped'),
                    'auxiliary endpoint stopped before revoke barrier')
            journal(root, 'driver', 'revoke')
            await send(host, f'END {hg}')
            require(await event(host, 'CLOSED') == [hg] and await event(view, 'CLOSED') == [vg], 'lease close generations')
            async with asyncio.timeout(5):
                await asyncio.gather(*(closed_stream(rd, name + ' proxy') for name, rd in readers.items()),
                                     *(e.wait() for e in stopped.values()))
                await asyncio.gather(*(refused(port) for port in proxies))
            require(not errors and opens == dict.fromkeys(RELAY, 1), 'unexpected downstream activity')
            require(all(len(seen(r, 'audio_stopped')) == 1 for r in (0, 1)), 'audio worker did not close')
            require(all(len(seen(r, 'clipboard_started')) == len(seen(r, 'clipboard_stopped')) for r in (0, 1)),
                    'clipboard STA leaked')
            for r in (0, 1):
                require(len(seen(r, 'lease_retired', closed=True, grant_cleared=True, children=0, backend_empty=True,
                                 drop_slot_cleared=True)) == 1, 'lease not cleared')
            require(len(seen(1, 'drop_sender_stopped')) == 1 and not list(drop.mailbox.iterdir()) and
                    {p.name for p in drop.inbox.iterdir()} == {drop.completed.name} and
                    output.read_bytes() == DROP_BODY and drop.completed.read_bytes() == DROP_BODY and
                    drop.interrupted.read_bytes() == drop.partial * 2, 'drop teardown or source preservation failed')
            report.update(closed_generations=2, proxies_refused=len(proxies), downstream_closed=len(stopped),
                          audio_workers_stopped=2, mailbox_cleared=True, interrupted_staging_removed=True)
        finally:
            for child in children:
                if child.returncode is None:
                    with suppress(OSError):
                        await send(child, 'QUIT')
            for child in children:
                try:
                    stdout, stderr = await asyncio.wait_for(child.communicate(), 5)
                except TimeoutError:
                    child.kill()
                    await child.communicate()
                    errors.append('sidecar required forced shutdown')
                else:
                    journal(root, 'driver', 'sidecar_exit', pid=child.pid, rc=child.returncode)
                    if child.returncode or stdout or stderr:
                        errors.append(f'sidecar {child.pid} rc={child.returncode}, stderr={stderr.decode(errors="replace")}')
            require(not errors, '; '.join(errors))

    rows = trace(root)
    endpoints.update(row['port'] for row in rows if row['event'] in ('attach', 'bridge'))
    async with asyncio.timeout(5):
        await asyncio.gather(*(refused(port) for port in endpoints))
    udp = [row['udp'] for row in rows if row['event'] == 'endpoints']
    require(len(set(udp)) == 2, 'missing UDP endpoint evidence')
    for port in udp:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((LOOPBACK, port))
    require(sum(row['event'] == 'go_exited' for row in rows) == len(children) == 2 and
            not any((root / code).exists() for code in codes), 'broker or discovery teardown incomplete')
    report.update(loopback_tcp_refused=len(endpoints), loopback_udp_rebound=len(udp),
                  python_sidecars_exited=len(children), go_brokers_exited=2,
                  six_attachment_pass=report['clipboard']['bidirectional_unicode'] and len(wanted) == 6)
    return report


def launch(archive, log, expected_sha):
    import win32api
    import win32job
    require(digest(archive) == expected_sha, 'unexpected release candidate SHA-256')
    scratch = Path(os.environ['TMPDIR']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='n9a-', dir=scratch) as path:
        root = Path(path)
        with zipfile.ZipFile(archive) as package:
            names = package.namelist()
            require(len(names) == len(set(names)) == 201, 'unexpected archive member count')
            for name in names:
                p = PurePosixPath(name)
                require(p.parts[0] == PACKAGE and '..' not in p.parts and ':' not in name and chr(92) not in name,
                        'unsafe archive member')
            package.extractall(root)
        bundle = root / PACKAGE
        runtime = bundle / 'runtime/python.exe'
        for role in ('0', '1', 'driver'):
            (root / (role + '.jsonl')).touch(exist_ok=False)
        job = win32job.CreateJobObject(None, '')
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        proc = None
        try:
            proc = subprocess.Popen([str(runtime), '-I', '-B', str(Path(__file__).resolve()), '--driver',
                                     str(bundle), str(root)], cwd=bundle, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            handle = win32api.OpenProcess(0x0101, False, proc.pid)
            try:
                win32job.AssignProcessToJobObject(job, handle)
            finally:
                handle.Close()
            out, err = proc.communicate(input=b'1', timeout=70)
            remaining = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']
            require(remaining == 0, 'job still has live processes')
        finally:
            job.Close()
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)
            report = json.loads(out) if proc is not None and proc.returncode == 0 and 'out' in locals() else None
            if report is not None:
                report['archive_sha256'] = expected_sha
            evidence = dict(archive=archive.name, archive_sha256=expected_sha, scratch=str(root), trace=trace(root), report=report,
                            worker_exit=proc.returncode if proc is not None else None,
                            stderr=err.decode(errors='replace') if 'err' in locals() else None)
            log.write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    evidence['scratch_removed'] = not root.exists()
    evidence['job_active_processes'] = remaining
    log.write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    require(evidence['scratch_removed'], 'scratch remains')
    if report is None or err:
        print(evidence['stderr'], file=sys.stderr)
        return 2
    print(json.dumps(dict(report, log=str(log), scratch_removed=True, job_active_processes=remaining), sort_keys=True))
    return 0 if report['six_attachment_pass'] else 1


def main():
    # Embedded isolated Python omits the harness directory; only load helpers
    # from this script's directory, not PYTHONPATH or the current directory.
    args = sys.argv[1:]
    if args[:1] == ['--sidecar'] and len(args) == 5:
        bundle, root = map(Path, args[1:3])
        require(bundle.parent == root and bundle.name == PACKAGE and root.name.startswith('n9a-'), 'private QA bundle required')
        sys.path.insert(0, str(bundle))
        asyncio.run(sidecar(bundle, root, int(args[3]), Path(args[4])))
        return 0
    if args[:1] == ['--driver'] and len(args) == 3:
        require(sys.stdin.buffer.read(1) == b'1', 'Windows job not armed')
        print(json.dumps(asyncio.run(driver(*map(Path, args[1:])))))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--sha256', default=SHA, help='pin the exact candidate (default: ready2 baseline)')
    opt = parser.parse_args()
    return launch(opt.archive.resolve(strict=True), opt.log.resolve(), opt.sha256)


if __name__ == '__main__':
    raise SystemExit(main())