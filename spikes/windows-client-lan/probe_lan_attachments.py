"""Run one authorized lease between two bundled backend devices on local loopback.

Run on Windows with OpenSSL: python -B probe_lan_attachments.py ARCHIVE.zip
Two independently configured Backend instances use the extracted Python runtime
and real pinned mTLS sockets. No peer addresses, deployment or OS peripherals.
This tests backend attachments, not the sidecar pipes, physical LAN or desktop UX.
"""
import argparse
import asyncio
from concurrent.futures import Future
from contextlib import AsyncExitStack, suppress
import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import zipfile


LOOPBACK = '127.0.0.1'
CODES = ('310000001', '310000002')  # controlled, controller
HOSTNAME = 'synthetic-qa.test'
PACKAGE = 'RemoteClientLanTrial'
CRLF = bytes([13, 10])
BODY = b'qa-video-transport:' + bytes(range(256)) * 257
RELAY = {
    'http': (b'GET /live HTTP/1.1' + CRLF + b'Host: synthetic-qa.test' + CRLF * 2,
             b'HTTP/1.1 200 OK' + CRLF + f'Content-Length: {len(BODY)}'.encode() + CRLF * 2 + BODY),
    'input': (b'p 2345 6789' + bytes([10]) + b'k 117 d' + bytes([10]) + b'k 117 u' + bytes([10]),
              b'qa-input-received'),
    'cursor': (b'qa-subscribe-cursor', b'qa-cursor-shape:' + bytes([3, 40, 180, 255]) * 4),
}
TEXT = ('controlled QA: \u4e2d\u6587\r\n\U0001f680', 'controller QA: \u6d4b\u8bd5\n\U0001f30d')
DROP_POINT = (0, 640, 480, 320, 240)
DROP_BODY = bytes(range(256)) * 7


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def make_identities(scratch):
    def openssl(*args):
        subprocess.run(['openssl', *args], cwd=scratch, timeout=10, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=Local LAN QA CA', '-keyout', 'ca.key', '-out', 'ca.pem',
            '-addext', 'basicConstraints=critical,CA:TRUE',
            '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
    (scratch / 'leaf.ext').write_text(chr(10).join((
        'basicConstraints=critical,CA:FALSE', 'keyUsage=critical,digitalSignature,keyEncipherment',
        'extendedKeyUsage=serverAuth,clientAuth', 'subjectAltName=DNS:' + HOSTNAME, '')), encoding='ascii')
    for code in CODES:
        openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=' + HOSTNAME,
                '-keyout', code + '.key', '-out', code + '.csr')
        openssl('x509', '-req', '-in', code + '.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key',
                '-CAcreateserial', '-days', '1', '-out', code + '.pem', '-extfile', 'leaf.ext')
    (scratch / 'ca.key').unlink()


def config(scratch, code, peer, port, sources):
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert((scratch / (peer + '.pem')).read_text())).hexdigest()
    path = scratch / (code + '.json')
    path.write_text(json.dumps(dict(
        device_code=code, listen=dict(address=LOOPBACK, port=port[code]),
        tls=dict(ca='ca.pem', cert=code + '.pem', key=code + '.key'), channels=sources,
        peers={peer: dict(address=LOOPBACK, port=port[peer], server_name=HOSTNAME, pin=pin)},
        clipboard=True, audio=True, drop=True,
    )), encoding='ascii')
    return path


async def closed_stream(reader, label):
    try:
        require(await reader.read(1) == b'', label + ': unexpected bytes at close')
    except ConnectionResetError:
        # The shipped backend aborts the relay transport on END. Observe the
        # resulting peer closure; the probe never resets a connection itself.
        pass


async def close_writer(writer):
    writer.close()
    with suppress(ConnectionError):
        await writer.wait_closed()


async def refused(port):
    try:
        _, writer = await asyncio.open_connection(LOOPBACK, port)
    except ConnectionRefusedError:
        return
    await close_writer(writer)
    raise RuntimeError(f'test port {port} still accepted a connection')


class ClipboardFixture:
    """Substitute the OS boundary, not the shipped clipboard exchange."""
    def __init__(self, index):
        self.applied = asyncio.Event()
        self.stopped = asyncio.Event()
        self.index = index
        self.seeded = False
        self.ready = Future()
        self.ready.set_result(None)

    async def call(self, operation, *args):
        if operation == 'poll':
            first = not self.seeded
            self.seeded = True
            return first, 1, TEXT[self.index] if first else None
        if operation == 'apply':
            require(args == (TEXT[1 - self.index],), 'clipboard: remote Unicode differs')
            self.applied.set()
        else:
            require(operation == 'offer' and args == (0, ()), 'clipboard: unexpected file offer')
        return True

    async def close(self):
        self.stopped.set()


def synthetic_opus(ffmpeg):
    # Distinct deterministic stereo samples; no recording or playback device.
    pcm = b''.join(struct.pack('<hh', (i % 120 - 60) * 18, (i % 80 - 40) * 24)
                   for i in range(5760))
    opus = subprocess.run([str(ffmpeg), '-nostdin', '-v', 'error',
                           '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0',
                           '-c:a', 'libopus', '-fflags', '+bitexact', '-flags:a', '+bitexact',
                           '-f', 'opus', 'pipe:1'],
                          input=pcm, capture_output=True, check=True, timeout=8).stdout
    require(opus.startswith(b'OggS') and b'OpusHead' in opus and len(opus) > 100,
            'audio: fixture encoder did not produce Ogg Opus')
    return opus


class DropFixture:
    def __init__(self, scratch, module):
        self.module = module
        self.inbox = scratch / 'destination'
        self.mailbox = scratch / 'mailbox'
        self.inbox.mkdir()
        self.mailbox.mkdir()
        self.completed = scratch / 'complete.bin'
        self.interrupted = scratch / 'interrupted.bin'
        self.chunk = module.wire.CHUNK
        self.partial = (bytes(reversed(range(256))) * (1 + self.chunk // 256))[:self.chunk]
        self.completed.write_bytes(DROP_BODY)
        self.interrupted.write_bytes(self.partial * 2)
        self.copied = asyncio.Event()
        self.blocked = asyncio.Event()
        self.stopped = asyncio.Event()

    def install(self):
        send = self.module.send
        watch = self.module.watch_mailbox

        async def resolve(_helper, point):
            require(point == DROP_POINT, 'drop: incorrect destination coordinates')
            return self.inbox

        async def hold_second_chunk(wr, message):
            if message[0] == 'data' and message[3] == self.chunk:
                require(message[4] == self.partial, 'drop: incorrect second chunk')
                self.blocked.set()  # Host asked for chunk 2, so chunk 1 is already staged.
                try:
                    await asyncio.Future()
                finally:
                    self.stopped.set()
            await send(wr, message)

        async def observe_receipt(mailbox, _status, transfer):
            def receive(status):
                require(status == 'DROP_COPIED', 'drop: sender did not receive success')
                self.copied.set()
            await watch(mailbox, receive, transfer)

        self.module.resolve_on_host = resolve
        self.module.send = hold_second_chunk
        self.module.watch_mailbox = observe_receipt

    def offer(self, source):
        wire = self.module.drop
        tick = ctypes.windll.kernel32.GetTickCount64
        tick.restype = ctypes.c_uint64
        path = str(source).encode('utf-16le')
        record = wire.HEADER.pack(tick(), 0x31504452, *DROP_POINT, 1)
        staging = self.mailbox / 'fixture-record'
        staging.write_bytes(record + wire.U32.pack(len(path) // 2) + path)
        staging.rename(self.mailbox / 'pending')

    async def verify_live(self):
        while not (self.mailbox / 'ready').is_file():
            await asyncio.sleep(.02)
        self.offer(self.completed)
        await self.copied.wait()
        require((self.inbox / self.completed.name).read_bytes() == DROP_BODY,
                'drop: published contents differ')
        self.offer(self.interrupted)
        await self.blocked.wait()
        staged = list(self.inbox.glob('.rtc-drop-*.part'))
        require(len(staged) == 1 and staged[0].stat().st_size == self.chunk,
                'drop: expected exactly one staged chunk before END')
        require(not (self.inbox / self.interrupted.name).exists(), 'drop: published an incomplete file')

    def verify_closed(self):
        require(self.stopped.is_set(), 'drop: interrupted sender did not stop')
        require(not list(self.mailbox.iterdir()), 'drop: mailbox not cleared')
        require({p.name for p in self.inbox.iterdir()} == {self.completed.name},
                'drop: partial file remained after END')
        require((self.inbox / self.completed.name).read_bytes() == DROP_BODY and
                self.completed.read_bytes() == DROP_BODY and
                self.interrupted.read_bytes() == self.partial * 2,
                'drop: completed output or source changed on revoke')


def install_auxiliary(scratch, host, controller):
    import clipboard_file_session as clip

    clips = [ClipboardFixture(i) for i in range(2)]

    def clipboard_sta(_images, read):
        return clips[0 if read.__self__.wr.get_extra_info('ssl_object').server_side else 1]

    clip.ClipboardSTA = clipboard_sta
    audio = host.cfg.audio.module
    opus = synthetic_opus(host.cfg.audio.audio_encoder)
    audio_received = asyncio.Event()
    audio_stopped = [asyncio.Event(), asyncio.Event()]

    async def send_opus(_, writer, valid):
        require(valid(), 'audio: started without a grant')
        try:
            writer.write(opus)
            await writer.drain()
            await asyncio.Future()
        finally:
            audio_stopped[0].set()

    async def receive_opus(_, reader, _status, _control):
        try:
            require(await reader.readexactly(len(opus)) == opus, 'audio: Opus bytes differ')
            audio_received.set()
            await closed_stream(reader, 'audio')
        finally:
            audio_stopped[1].set()

    audio.host = send_opus
    audio.play_stream = receive_opus
    controller.cfg.audio.control = scratch / 'unused-audio-control'
    controller.cfg.audio.windows = False
    drop = DropFixture(scratch, host.cfg.drop.module)
    drop.install()
    controller.cfg.drop.mailbox = drop.mailbox
    return clips, audio_received, audio_stopped, drop, hashlib.sha256(opus).hexdigest()


async def run_lease(scratch):
    import lan_backend as lan

    async with asyncio.timeout(25), AsyncExitStack() as stack:
        live = {name: asyncio.Event() for name in RELAY}
        stopped = {name: asyncio.Event() for name in RELAY}
        source_group = asyncio.TaskGroup()
        sources = {}
        for name, (request, response) in RELAY.items():
            async def endpoint(rd, wr, name=name, request=request, response=response):
                try:
                    require(await rd.readexactly(len(request)) == request, name + ': downstream bytes differ')
                    await lan.send(wr, response)
                    live[name].set()
                    await closed_stream(rd, name + ' downstream')
                    stopped[name].set()
                finally:
                    await close_writer(wr)

            def accept(rd, wr, endpoint=endpoint):
                source_group.create_task(endpoint(rd, wr))

            server = await stack.enter_async_context(await asyncio.start_server(accept, LOOPBACK, 0))
            sources[name] = server.sockets[0].getsockname()[1]
        await stack.enter_async_context(source_group)

        sockets = {code: stack.enter_context(socket.socket()) for code in CODES}
        for sock in sockets.values():
            sock.bind((LOOPBACK, 0))
        ports = {code: sock.getsockname()[1] for code, sock in sockets.items()}
        queues = [asyncio.Queue(), asyncio.Queue()]
        devices = []
        for code, peer, events in zip(CODES, reversed(CODES), queues):
            cfg = lan.load_config(config(scratch, code, peer, ports, sources))
            backend = lan.Backend(cfg)
            backend.event = lambda *words, events=events: events.put_nowait(words)
            await stack.enter_async_context(await asyncio.start_server(
                backend.incoming, sock=sockets[code], ssl=cfg.contexts[1],
                ssl_handshake_timeout=lan.TIMEOUT, ssl_shutdown_timeout=1))
            devices.append(backend)

        host, controller = devices
        host_events, controller_events = queues
        clips, audio_received, audio_stopped, drop, opus_sha256 = install_auxiliary(scratch, host, controller)

        async def stop_devices():
            for backend in devices:
                backend.end()
            tasks = set().union(*(backend.workers for backend in devices))
            tasks.update(backend.lease.task for backend in devices if backend.lease)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

        stack.push_async_callback(stop_devices)
        # PASSWORD enables inbound; the single lease uses the explicit approval path.
        host.command(['PASSWORD', '000000'])
        controller.command(['CONNECT', CODES[0], '-'])
        require(await host_events.get() == ('REQUEST', CODES[1]), 'expected one approval request')
        require(not any(event.is_set() for event in live.values()), 'fixture used before approval')
        require(not any(clip.seeded for clip in clips) and not audio_received.is_set() and
                not list(drop.mailbox.iterdir()), 'auxiliary activity before approval')
        host.command(['ACCEPT'])
        require(await host_events.get() == ('HOST',), 'controlled side did not grant the lease')
        view = await controller_events.get()
        require(len(view) == 4 and view[0] == 'VIEW', 'controller did not get three proxies')
        proxies = tuple(map(int, view[1:]))
        readers = []
        for (name, (request, response)), port in zip(RELAY.items(), proxies):
            rd, wr = await asyncio.open_connection(LOOPBACK, port)
            stack.push_async_callback(close_writer, wr)
            await lan.send(wr, request)
            require(await rd.readexactly(len(response)) == response, name + ': proxy bytes differ')
            readers.append(rd)
        await asyncio.gather(*(event.wait() for event in live.values()))
        await asyncio.gather(*(clip.applied.wait() for clip in clips), audio_received.wait())
        await drop.verify_live()
        require(not any(event.is_set() for event in stopped.values()), 'relay closed before END')
        leases = [device.lease for device in devices]
        require(all(lease and sorted(lease.children.values()) == list(range(6)) for lease in leases),
                'expected all six attachments live on each device before END')
        require(not any(clip.stopped.is_set() for clip in clips) and
                not any(event.is_set() for event in audio_stopped) and not drop.stopped.is_set(),
                'auxiliary endpoint stopped before END')
        host.command(['END'])
        require(await host_events.get() == ('CLOSED',), 'controlled side did not close')
        require(await controller_events.get() == ('CLOSED',), 'controller did not close')
        await asyncio.gather(*(closed_stream(rd, name + ' proxy') for name, rd in zip(RELAY, readers)))
        await asyncio.gather(*(event.wait() for event in stopped.values()))
        require(all(device.lease is None for device in devices), 'device retained lease')
        require(all(lease.closed and lease.token is None and not lease.children for lease in leases),
                'lease retained its grant or attachments')
        require(all(clip.stopped.is_set() for clip in clips), 'clipboard: endpoints not closed')
        require(all(event.is_set() for event in audio_stopped), 'audio: endpoints not closed')
        slot = leases[0].drop_slot
        require(slot is not None and all(getattr(slot, name) is None
                for name in ('batch', 'expiry', 'offer', 'result', 'deadline')), 'drop: resume slot retained')
        drop.verify_closed()
        await asyncio.gather(*(refused(port) for port in proxies))

    await asyncio.gather(*(refused(port) for port in (*ports.values(), *sources.values())))
    channels = dict.fromkeys(RELAY, 'bytes matched; both ends closed')
    channels.update(clipboard='Unicode matched both ways; both endpoints stopped',
                    audio='Opus bytes matched; both endpoints stopped',
                    drop='file matched; interrupted staging and mailbox removed')
    return dict(scope='two devices on IPv4 loopback', leases=1, proxy_ports_closed=True,
                fixture_ports_closed=True, channels=channels, opus_sha256=opus_sha256)


def extract_probe_assets(archive, scratch):
    features = {
        'clipboard_file_session.py', 'clipboard_filewire.py', 'clipboard_text.py', 'clipboard_virtual.dll',
        'rtc_audio.py', 'rtc_audio_capture.exe', 'rtc_audio_volume.exe', 'ffmpeg.exe', 'ffplay.exe',
        'rtc_drop_session.py', 'rtc_drop.py', 'rtc_drop_reverse.py', 'resolve.exe',
    }
    required = {f'{PACKAGE}/lan_backend.py', f'{PACKAGE}/runtime/python.exe'}
    required.update(f'{PACKAGE}/features/{name}' for name in features)
    with zipfile.ZipFile(archive) as package:
        members = package.namelist()
        missing = required.difference(members)
        require(not missing, 'incomplete QA bundle: missing ' + ', '.join(sorted(missing)))
        for name in members:
            parts = PurePosixPath(name).parts
            if name in required or (
                len(parts) == 3 and parts[:2] == (PACKAGE, 'runtime') and '/'.join(parts) == name
                and parts[2] not in ('.', '..') and ':' not in parts[2] and chr(92) not in parts[2]
            ):
                package.extract(name, scratch)
    return scratch / PACKAGE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='local, trusted Windows LAN QA bundle')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('the bundled runtime requires Windows')
    base = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='lan-attachments-', dir=base) as path:
        scratch = Path(path)
        bundle = extract_probe_assets(args.archive, scratch)
        make_identities(scratch)
        worker = [str(bundle / 'runtime/python.exe'), '-I', '-B', '-W', 'error::ResourceWarning',
                  str(Path(__file__).resolve()), '--worker']
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith('RTC_')}
        result = subprocess.run(worker, cwd=bundle, env=env, capture_output=True, text=True, timeout=35)
        if result.returncode or result.stderr:
            parser.exit(1, result.stderr or 'bundled probe failed without diagnostics' + chr(10))
        report = json.loads(result.stdout)
    report['scratch_removed'] = not scratch.exists()
    require(report['scratch_removed'], 'probe scratch directory remains')
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        bundle = Path(sys.executable).resolve().parent.parent
        require(Path.cwd() == bundle and bundle.name == PACKAGE and
                bundle.parent.name.startswith('lan-attachments-'), 'expected private extracted QA bundle')
        sys.path.insert(0, str(bundle))
        print(json.dumps(asyncio.run(run_lease(bundle.parent))))
    else:
        main()
