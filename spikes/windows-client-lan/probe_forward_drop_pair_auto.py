"""Opt-in synthetic forward drop: xj-f controller -> 126k-47lp receiver only.

The controller never writes pending; the pinned viewer publishes the actual
WM_DROPFILES record. Use the adjacent runbook. Importing this module is inert.
"""
import argparse
import asyncio
import base64
from contextlib import asynccontextmanager, contextmanager, suppress
import ctypes
from ctypes import wintypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess as sp
import sys

from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[1] / 'tools'
ARCHIVE = HERE / 'out/RemoteClientLanTrial-two-way-audio-drop-rebuild-qa.zip'
ARCHIVE_SHA = '7fc387eed0e4848f6efc197d3e937891c73621533835fdba3a283f5de841e04f'
APP = 'RemoteClientLanTrial'
LOCAL, REMOTE = '192.168.6.2', '192.168.6.146'
HOSTNAME = '126k-47lp'
CLEAN = 'stage=False processes=0 listeners=0 rules=0 tasks=0'
BODY = bytes(range(251)) * 3001
DIGEST = hashlib.sha256(BODY).hexdigest()

# The pinned embeddable runtime excludes the script directory under -I.
sys.path.insert(0, str(HERE))
try:
    from forward_drop_qa_host import TARGET, fixture_name, receiver_guard
finally:
    del sys.path[0]


def need(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def extract_pinned(archive, scratch):
    # ZIP contents are fixed by the digest checked on the same open file.
    with archive.open('rb') as raw:
        need(hashlib.file_digest(raw, 'sha256').hexdigest() == ARCHIVE_SHA, 'wrong candidate ZIP')
        with zipfile.ZipFile(raw) as bundle:
            bundle.extractall(scratch)
    return scratch / APP


def load_backend(bundle):
    # Avoid picking up a previously imported source-tree feature in QA tests.
    names = {p.stem for d in (bundle / 'features', bundle / 'engine/tools') for p in d.glob('*.py')}
    stash = {name: sys.modules.pop(name) for name in sorted(names) if name in sys.modules}
    spec = importlib.util.spec_from_file_location('_qa_bundle_backend', bundle / 'lan_backend.py')
    lan = importlib.util.module_from_spec(spec)
    lan.qa_import_state = (names, stash, sys.path[:])
    try:
        spec.loader.exec_module(lan)
    except BaseException:
        unload_backend(lan)
        raise
    return lan


def unload_backend(lan):
    names, stash, path = lan.qa_import_state
    for name in names:
        sys.modules.pop(name, None)
    sys.modules.update(stash)
    sys.path[:] = path


def backend(lan, path, local, peer, *, pristine=True):
    with path.open('rb') as stream:
        raw = stream.read(65537)
    need(len(raw) <= 65536, 'oversized QA config')
    cfg = json.loads(raw, object_pairs_hook=lan.unique)
    need(len(cfg['peers']) == 1 and cfg['listen']['address'] == local and
         next(iter(cfg['peers'].values()))['address'] == peer, 'unexpected QA endpoint')
    for leaf in cfg['tls'].values():
        p = path.parent / leaf
        need(Path(leaf).name == leaf and p.resolve(strict=True) == p, 'TLS asset outside staged device')
    if pristine:
        need(all(cfg[k] is False for k in ('audio', 'clipboard', 'drop')) and cfg['channels'] is None,
             'expected a fresh pair staging config')
    # Stock authorization/drop; no ManagedEngine. No media attachment is served.
    cfg.update(audio=False, clipboard=False, drop=True, channels=dict.fromkeys(lan.CHANNELS, 1))
    new = path.with_suffix('.forward-only.json')
    with new.open('x', encoding='ascii') as stream:
        json.dump(cfg, stream)
    cfg = lan.load_config(new)
    need(cfg.engine is None and cfg.audio is None and cfg.clipboard is None and
         Path(cfg.drop.module.__file__) == Path(lan.__file__).parent / 'features/rtc_drop_session.py',
         'unexpected QA backend module or active peripherals')
    cfg.drop.mailbox = None  # Set only for the controller, never from ambient RTC_ env.
    b = lan.Backend(cfg)
    q = asyncio.Queue()
    b.event = lambda *words: q.put_nowait(words)
    return b, q


async def expect(q, *wanted):
    event = await asyncio.wait_for(q.get(), 9)
    need(event == wanted, f'expected {wanted}, got {event}')


async def stop(b):
    b.end()
    tasks = set(b.workers)
    if b.lease:
        tasks.add(b.lease.task)
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 6)


def check_closed(lease):
    need(lease and lease.closed and lease.token is None and not lease.children and
         all(not srv.is_serving() for srv in lease.listeners), 'lease or attachment retained')
    slot = lease.drop_slot
    need(slot is None or all(getattr(slot, k) is None for k in ('batch', 'expiry', 'offer', 'result', 'deadline')),
         'resume state retained')


@asynccontextmanager
async def host_server(lan, b, *, sock=None):
    attach = b.attach

    async def drop_only(rd, wr, pin, token, index):
        if index == lan.DROP:
            return await attach(rd, wr, pin, token, index)

    b.attach = drop_only
    binding = dict(sock=sock) if sock is not None else dict(zip(('host', 'port'), b.cfg.listen))
    try:
        listener = await asyncio.start_server(b.incoming, **binding, ssl=b.cfg.contexts[1],
                        ssl_handshake_timeout=lan.TIMEOUT, ssl_shutdown_timeout=1)
        async with listener:
            try:
                yield
            finally:
                listener.close()
                await stop(b)
    finally:
        b.attach = attach


async def refused(port):
    from probe_lan_attachments import refused as closed
    # Winsock loopback refusal can arrive just after the 2 s SYN timeout.
    await asyncio.wait_for(closed(port), 4)


def tick():
    get = ctypes.windll.kernel32.GetTickCount64
    get.restype = ctypes.c_uint64
    return get()


class MailboxWatch:
    def __init__(self, controller, events, source):
        self.controller, self.events, self.source = controller, events, source
        self.mailbox = controller.cfg.drop.mailbox
        self.original = controller.cfg.drop.module.watch_mailbox
        self.status = asyncio.Queue(maxsize=1)
        self.armed = None

    async def watch(self, mailbox, _status, transfer):
        async def checked(point, paths):
            gate = self.armed
            if gate is None:
                return False
            # If the viewer published while its owned HWND/log was still being
            # checked, hold the original parsed record, not a copy or rewrite.
            expected = await asyncio.shield(gate)
            if (expected is None or tuple(point) != expected or paths != (str(self.source),)
                    or self.source.resolve(strict=True) != self.source or sha(self.source) != DIGEST):
                return False
            return await transfer(point, paths)
        await self.original(mailbox, self.status.put_nowait, checked)

    async def ready(self):
        view = await asyncio.wait_for(self.events.get(), 9)
        need(len(view) == 4 and view[0] == 'VIEW', f'expected VIEW, got {view}')
        async with asyncio.timeout(4):
            while not (self.mailbox / 'ready').is_file():
                await asyncio.sleep(.02)
        return tuple(map(int, view[1:]))

    async def drop(self, produce, *, native=False):
        need(self.armed is None and self.status.empty() and
             sorted(p.name for p in self.mailbox.iterdir()) == ['ready'], 'mailbox not exclusively ready')
        self.armed = gate = asyncio.get_running_loop().create_future()
        try:
            point = await asyncio.to_thread(produce) if native else produce()
            gate.set_result(point)
            verdict = await asyncio.wait_for(self.status.get(), 9)
            need(sorted(p.name for p in self.mailbox.iterdir()) == ['ready'], 'mailbox did not drain')
            return verdict
        finally:
            if not gate.done():
                gate.set_result(None)  # A failed producer cannot release the transfer gate.
            self.armed = None

    async def end(self):
        lease = self.controller.lease
        need(lease is not None, 'controller lease already gone')
        self.controller.command(['END'])
        await expect(self.events, 'CLOSED')
        check_closed(lease)
        need(not list(self.mailbox.iterdir()), 'mailbox not retired')
        await asyncio.gather(*(refused(port) for port in lease.local_ports))


@asynccontextmanager
async def controller_run(lan, b, events, source):
    watch = MailboxWatch(b, events, source)
    with patch.object(b.cfg.drop.module, 'watch_mailbox', watch.watch):
        try:
            yield watch
        finally:
            await stop(b)


def shell_point(receipt):
    try:
        w, h = receipt['video']
        x, y = receipt['point']
        n = receipt['safeCount']
        if (not all(type(v) is int for v in (w, h, x, y, n)) or n < 3 or
                not (640 <= w <= 4096 and 480 <= h <= 2160 and w % 2 == h % 2 == 0) or
                not (16 <= x < w - 16 and 16 <= y < h - 16)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError('no usable Shell point in the host preflight') from None
    return 0, w, h, x, y


def aim_point(rect, wanted):
    output, w, h, x, y = wanted
    l, t, r, b = rect

    def nearest(v, extent, size):
        need(extent >= 3, 'decoded picture too small')
        # Invert the viewer integer map, avoiding borders (the last pixel has special mapping).
        p = min(range(1, extent - 1), key=lambda p: abs(p * size // extent - v))
        mapped = p * size // extent
        need(abs(mapped - v) <= 8, 'no close client pixel for the Shell target')
        return p, mapped

    px, mx = nearest(x, r-l, w)
    py, my = nearest(y, b-t, h)
    return (l+px, t+py), (output, w, h, mx, my)


def viewer_tools():
    sys.path.append(str(TOOLS))
    import check_lan_viewer_drop_queue as native
    need(native.ARCHIVE_SHA256 == ARCHIVE_SHA, 'viewer QA pin disagrees')
    return native


def synthetic_view(bundle, root, wanted):
    system = os.environ['SystemRoot']
    env = dict(SystemRoot=system, WINDIR=system, PATH=str(Path(system) / 'System32'),
               TEMP=str(root), TMP=str(root), RTC_DROP_MAILBOX=str(root.parent / 'mailbox'))
    _, w, h, _, _ = wanted
    sp.run([str(bundle / 'features/ffmpeg.exe'), '-nostdin', '-v', 'error', '-f', 'lavfi',
            '-i', f'color=gray:s={w}x{h}:r=1', '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264',
            '-threads', '1', '-g', '1', '-preset', 'ultrafast', '-tune', 'zerolatency',
            '-bsf:v', 'filter_units=remove_types=6', '-f', 'h264', 'solid.h264'],
           cwd=root, env=env, check=True, timeout=8, creationflags=sp.CREATE_NO_WINDOW)
    return env


def viewer_drop(native, bundle, root, wanted, console, env, source):
    from contextlib import ExitStack
    from PIL import Image
    log = root / 'viewer.log'
    with ExitStack() as stack:
        listener = native.listener(stack)
        x, y = console.origin
        args = ['--annexb', 'solid.h264', '--input', f'127.0.0.1:{listener.getsockname()[1]}',
                '--mouse-mode', 'absolute', '--cursor-shape', 'video', '--display-output', str(wanted[0]),
                '--borderless', '--x', str(x), '--y', str(y), '--w', '320', '--h', '300',
                '--dump-every', '1', '--dump-dir', 'frames', '--json', 'stats.json', '--seconds', '15']
        viewer = bundle / 'viewer/ffdec_client.exe'
        pid, alive = stack.enter_context(console.launch(viewer, args, root, env, log))
        sink, addr = listener.accept()
        stack.enter_context(sink)
        need(addr[0] == '127.0.0.1', 'unexpected input sink peer')
        hwnd = native.wait(lambda: native.owned_window(pid), 'owned viewer window', alive)
        seq = root / 'frames/seq.csv'

        def frame():
            if seq.is_file():
                for row in seq.read_bytes().splitlines()[1:]:
                    cols = row.split(b',')
                    if len(cols) == 4 and cols[2] == b'1':
                        return seq.parent / f'{int(cols[0]):06d}.bmp'

        bmp = native.wait(frame, 'decoded candidate frame', alive)
        observed = tick()
        dpi = native.require(native.bind(native.u, 'GetDpiForWindow', native.w.UINT, native.w.HWND)(hwnd))
        title = (native.TITLE_DIP * dpi + 48) // 96
        cw, ch = native.CLIENT
        _, w, h, _, _ = wanted
        scale = min(cw / w, (ch - title) / h)
        dw, dh = int(w * scale), int(h * scale)
        expect_rect = ((cw-dw)//2, (ch+title-dh)//2, (cw+dw)//2, (ch+title+dh)//2)
        with Image.open(bmp) as image:
            need(image.size == native.CLIENT, 'incorrect candidate backbuffer size')
            luma = image.convert('L')
            mask = luma.point(lambda n: 255 if n >= 64 else 0)
            rect = mask.getbbox()
            need(rect == expect_rect and mask.crop(rect).getextrema() == (255, 255) and
                 luma.getextrema()[1] <= 192, f'wrong decoded picture rectangle: {rect} vs {expect_rect}')
        client, mapped = aim_point(rect, wanted)
        need(tick() - observed < 800, 'candidate frame no longer fresh enough for a probe')
        native.send_drop(pid, hwnd, client, source, authorize=console.target)

        def verdict():
            return next((line for line in log.read_bytes().splitlines()
                         if line in (b'file drop: queued', b'file drop: not accepted')), None)

        actual = native.wait(verdict, 'pinned viewer drop-handler verdict', alive, timeout=1.3)
        need(actual == b'file drop: queued', 'pinned viewer refused WM_DROPFILES')
        native.log_event(stage='viewer_queued', pid=pid, picture=rect, client=client, mapped=mapped)
        need(native.owned_window(pid) == hwnd, 'refusing to close a non-fixture window')
        native.require(native.post(hwnd, native.WM_CLOSE, 0, 0))
        need(alive(5_000) == 0, 'owned viewer did not exit cleanly')
        stats = json.loads((root / 'stats.json').read_text(encoding='utf-8'))
        need(stats['video'] == [w, h] and stats['decode_mode'] == 'd3d11' and stats['presented'] > 0 and
             b'input events sent: 0' in log.read_bytes().splitlines(), 'unexpected viewer stats/input')
        console.guard()
        return mapped


def emit(path, message):
    tmp = path.with_name(path.name + '.tmp')
    with tmp.open('x', encoding='ascii') as stream:
        json.dump(message, stream)
    tmp.rename(path)


def console_idle():
    from check_rtc_foreground_desktop import inspect, u
    state = inspect()
    stamp = (wintypes.DWORD * 2)(8, 0)
    u.GetLastInputInfo.argtypes = (ctypes.POINTER(wintypes.DWORD),)
    u.GetForegroundWindow.restype = wintypes.HWND
    foreground = u.GetForegroundWindow()
    need(state['interactive_console'] and foreground and u.GetLastInputInfo(stamp) and
         ((tick() - stamp[1]) & 0xffffffff) >= 15000, 'receiver is not on an idle, unlocked console')
    return state['session'], stamp[1], foreground


def shell_phase(bundle, role):
    ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    # Select an existing, operator-prepared target. This mode does not open,
    # raise, move or close any Explorer window.
    run = sp.run([str(ps), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                  str(bundle / 'forward_drop_qa_windows.ps1'), '-Root', str(bundle), '-Role', role, '-ExistingOnly'],
                 cwd=bundle, timeout=18, capture_output=True, creationflags=sp.CREATE_NO_WINDOW)
    path = bundle / 'qa-results' / f'drop-qa-{role}.json'
    need(path.is_file(), f'Shell {role} did not leave a receipt (rc={run.returncode})')
    result = json.loads(path.read_text(encoding='utf-8-sig'))
    need(run.returncode == 0 and 'error' not in result, f'Shell {role}: {result}')
    return result


async def receive_one(lan, b, q, bundle, target, center, desktop):
    session = b.cfg.drop.module
    source_name = fixture_name(bundle.parent.name)
    notes = []
    resolved = []
    real = session.resolve_on_host

    async def checked(helper, point):
        need(console_idle() == desktop, 'receiver console/input changed')
        if point[:3] != center[:3] or any(abs(p-c) > 8 for p, c in zip(point[3:], center[3:])):
            return None
        actual = await real(helper, point)
        need(console_idle() == desktop, 'receiver console/input changed during resolution')
        resolved.append(tuple(point))
        return actual

    peer, = b.cfg.peers
    async with asyncio.timeout(38):
        with patch.object(session, 'resolve_on_host', checked), receiver_guard(session, target, source_name, notes.append):
            async with host_server(lan, b):
                b.command(['PASSWORD', f'{secrets.randbelow(1000000):06d}'])
                emit(bundle / 'qa-results/ready.json', dict(tag=bundle.parent.name, point=center))
                need(await asyncio.wait_for(q.get(), 23) == ('REQUEST', peer), 'expected scoped approval request')
                need(console_idle() == desktop, 'receiver console/input changed before grant')
                b.command(['ACCEPT'])
                await expect(q, 'HOST')
                lease = b.lease
                need(await asyncio.wait_for(q.get(), 23) == ('CLOSED',), 'expected controller lease END')
                check_closed(lease)
        out = target / source_name
        need(notes == ['ARMED', 'MATCH_RESOLVER', 'MATCH_RESOLVER'] and len(resolved) == 2 and
             resolved[0] == resolved[1] and list(target.iterdir()) == [out] and sha(out) == DIGEST,
             f'receiver proof incomplete: {notes}, points={resolved}')
    return dict(sha256=DIGEST, bytes=len(BODY), no_parts=True, drops=resolved, lease_revoked=True)


def receiver_worker():
    bundle = HERE
    fixture_name(bundle.parent.name)
    base = Path(os.environ['LOCALAPPDATA']).resolve(strict=True) / 'HermesRtcTrial'
    need(socket.gethostname().casefold() == HOSTNAME and bundle == base / bundle.parent.name / APP and
         Path(sys.executable).resolve() == bundle / 'runtime/python.exe', 'unscoped receiver worker')
    for key in tuple(os.environ):
        if key.upper().startswith('RTC_'):
            del os.environ[key]
    result = bundle / 'qa-results'
    target = bundle / 'qa-forward-drop-shell' / TARGET
    need(result.resolve(strict=True) == result and target.resolve(strict=True) == target and
         result.is_dir() and target.is_dir(), 'missing scoped staging directories')
    (result / 'attempt').touch(exist_ok=False)
    lan = load_backend(bundle)
    try:
        # The embedded runtime's ._pth omits the script directory.
        with suppress(ValueError):
            sys.path.remove(str(bundle))
        sys.path.insert(0, str(bundle))
        desktop = console_idle()
        b, q = backend(lan, bundle / 'device/config.json', REMOTE, LOCAL)
        center = shell_point(shell_phase(bundle, 'host'))
        need(console_idle() == desktop, 'receiver console/input changed while checking Shell fixture')
        proof = asyncio.run(receive_one(lan, b, q, bundle, target, center, desktop))
        emit(result / 'final.json', dict(proof, tag=bundle.parent.name))
    except Exception as exc:
        emit(result / 'failure.json', dict(error=str(exc), tag=bundle.parent.name))
        raise
    finally:
        unload_backend(lan)


def ready_point(receipt, tag):
    point = receipt.get('point')
    need(receipt.get('tag') == tag and type(point) is list and len(point) == 5 and point[0] == 0,
         'host ready receipt does not match this run')
    return shell_point(dict(video=point[1:3], point=point[3:], safeCount=3))


async def send_two(native, console, bundle, center):
    root = bundle / 'qa-controller'
    root.mkdir()
    mailbox = root / 'mailbox'
    mailbox.mkdir()
    source = root / fixture_name(bundle.parent.name)
    with source.open('xb') as stream:
        stream.write(BODY)
    cases = []
    for name in ('first', 'collision'):
        view = root / name
        view.mkdir()
        cases.append((view, synthetic_view(bundle, view, center)))
    lan = load_backend(bundle)
    try:
        b, events = backend(lan, bundle / 'device/config.json', LOCAL, REMOTE)
        b.cfg.drop.mailbox = mailbox
        peer, = b.cfg.peers
        async with asyncio.timeout(25), controller_run(lan, b, events, source) as watch:
            b.command(['CONNECT', peer, '-'])
            await watch.ready()
            mapped = []
            for (view, env), expected in zip(cases, ('DROP_COPIED', 'DROP_REJECTED')):
                def produce():
                    point = viewer_drop(native, bundle, view, center, console, env, source)
                    mapped.append(point)
                    return point
                status = await watch.drop(produce, native=True)
                need(status == expected, f'expected {expected}, got {status}')
                native.log_event(stage='transfer_verdict', verdict=status)
            need(sha(source) == DIGEST, 'controller fixture source changed')
            await watch.end()
            return mapped
    finally:
        unload_backend(lan)


def verify_archive_pin(path):
    need(path == ARCHIVE and sha(path) == ARCHIVE_SHA, 'wrong pinned candidate archive')


def host_task(ps, info):
    root, port, tag = info['remote'], info['remote_port'], info['tag']
    body = (f"& '{root}/runtime/python.exe' -I -B '{root}/{Path(__file__).name}' --receiver-worker; "
            'exit $LASTEXITCODE')
    code = base64.b64encode(body.encode('utf-16le')).decode('ascii')
    ps(f"$n='Hermes-Rtc-{tag}'; $rule='Hermes-Rtc-Verify-{tag}'; "
       "$u=(Get-CimInstance Win32_ComputerSystem).UserName; if (!$u) {throw 'no console user'}; "
       f"if ($u -ine '{HOSTNAME}/Administrator'.Replace('/',[char]92)) {{throw 'wrong console user for staged ACL'}}; "
       "if ((Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) -or "
       "(Get-NetFirewallRule -Name $rule -ErrorAction SilentlyContinue)) {throw 'trial resource already exists'}; "
       f"New-NetFirewallRule -Name $rule -DisplayName $rule -Direction Inbound -Action Allow "
       f"-Program '{root}/runtime/python.exe' -Protocol TCP -LocalPort {int(port)} "
       f"-LocalAddress '{REMOTE}' -RemoteAddress '{LOCAL}' -Profile Any | Out-Null; "
       f"$a=New-ScheduledTaskAction -Execute wscript.exe -Argument '//B //Nologo \"{root}/trial_quiet.vbs\" {code}'; "
       "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited; "
       "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
       "-ExecutionTimeLimit (New-TimeSpan -Seconds 85); "
       "Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s | Out-Null; "
       'Start-ScheduledTask -TaskName $n', remote=True)


def read_host(ps, info, name, seconds):
    root = info['remote'] + '/qa-results'
    text = ps(f"$d=[DateTime]::UtcNow.AddSeconds({seconds}); "
              f"do {{foreach ($leaf in 'failure','{name}') {{ $p='{root}/'+$leaf+'.json'; "
              "if (Test-Path -LiteralPath $p) {Get-Content -LiteralPath $p -Raw; exit} }; "
              "Start-Sleep -Milliseconds 150 } until ([DateTime]::UtcNow -ge $d); "
              "throw 'receiver receipt timed out'", remote=True)
    result = json.loads(text)
    need(result.get('tag') == info['tag'] and 'error' not in result, f'receiver blocked: {result}')
    return result


def scoped_host():
    from stage_pair_trial import HOST, PEER, PEER_NAME
    need(socket.gethostname().casefold() == 'xj-f' and (HOST, PEER, PEER_NAME) == (LOCAL, REMOTE, HOSTNAME),
         'only xj-f controller to the scoped replacement receiver is supported')
    verify_archive_pin(ARCHIVE)


def clean(info):
    from clean_pair_trial import recover
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(recover, side, info) for side in (False, True)]
        results = [job.result() for job in jobs]
    need(results == [CLEAN, CLEAN], f'cleanup unverified: {results}')
    print('FORWARD_AUTO_CLEAN', *results, flush=True)


def prepare_pair(receipt_path):
    from stage_pair_trial import ps, stage, upload
    scoped_host()
    need(not receipt_path.exists() and not receipt_path.with_name(receipt_path.name + '.tmp').exists(),
         'give a fresh receipt filename outside the staging tree')
    native = viewer_tools()
    os.environ['RTC_TRIAL_ARCHIVE'] = str(ARCHIVE)
    receipt = []

    def prepared(info):
        receipt.append(info)
        emit(receipt_path, info)
        print(json.dumps(info), flush=True)  # durable via the runbook's Tee

    try:
        info = stage(two_way=True, unified=True, on_prepared=prepared)
        bundle = Path(info['local'])
        files = [Path(__file__), HERE / 'forward_drop_qa_windows.ps1', HERE / 'forward_drop_qa_host.py',
                 HERE / 'trial_quiet.vbs', TOOLS / 'check_rtc_foreground_desktop.py']
        validate_receipt(info)
        upload(files, info['remote'])
        with zipfile.ZipFile(ARCHIVE) as zipf:
            for leaf in ('lan_backend.py', 'features/rtc_drop.py', 'features/rtc_drop_session.py',
                         'features/resolve.exe', 'engine/tools/input_server.py', 'runtime/python.exe',
                         'features/ffmpeg.exe', *('viewer/' + member for member in native.VIEWER_MEMBERS)):
                expected = hashlib.sha256(zipf.read(APP + '/' + leaf)).hexdigest()
                need(sha(bundle / leaf) == expected, f'local ZIP readback mismatch: {leaf}')
                if leaf not in ('features/ffmpeg.exe', *('viewer/' + m for m in native.VIEWER_MEMBERS)):
                    observed = ps(f"(Get-FileHash -LiteralPath '{info['remote']}/{leaf}').Hash", remote=True)
                    need(observed.lower() == expected, f'remote ZIP readback mismatch: {leaf}')
        for f in files:
            observed = ps(f"(Get-FileHash -LiteralPath '{info['remote']}/{f.name}').Hash", remote=True)
            need(observed.lower() == sha(f), f'receiver QA code mismatch: {f.name}')
        root = info['remote']
        ps(f"New-Item -ItemType Directory -Path '{root}/qa-results', "
           f"'{root}/qa-forward-drop-shell/{TARGET}' | Out-Null", remote=True)
        emit(bundle / 'qa-prepared.json', info)
    except BaseException:
        if receipt:
            clean(receipt[0])
        raise
    print('FORWARD_AUTO_PREPARED', root + '/qa-forward-drop-shell', flush=True)


def validate_receipt(info):
    from stage_pair_trial import BASE, REMOTE as REMOTE_BASE
    tag = info['tag']
    fixture_name(tag)
    local = BASE.resolve() / tag / APP
    need(info.get('local') == str(local) and info.get('remote') == f'{REMOTE_BASE}/{tag}/{APP}' and
         info.get('peer_name') == HOSTNAME and
         all(type(info.get(key)) is int and 1 <= info[key] <= 65535 for key in ('port', 'remote_port')) and
         all(re.fullmatch('[0-9]{9}', info.get(key, '')) for key in ('local_code', 'remote_code')),
         'invalid stage receipt')
    return local


def run_pair(receipt_path):
    from stage_pair_trial import ps
    scoped_host()
    info = json.loads(receipt_path.read_text(encoding='utf-8'))
    bundle = validate_receipt(info)
    need(bundle.resolve(strict=True) == bundle and
         json.loads((bundle / 'qa-prepared.json').read_text(encoding='ascii')) == info,
         'receipt is not a completed fresh staging')
    native = viewer_tools()
    console = native.VisibleConsole()  # Before SSH, viewer, listener or firewall.
    print(json.dumps(info), flush=True)
    need(ps('$env:COMPUTERNAME', remote=True).casefold() == HOSTNAME, 'peer identity changed after staging')
    with (bundle / 'qa-attempt').open('x'):
        pass
    try:
        console.guard()
        host_task(ps, info)
        point = ready_point(read_host(ps, info, 'ready', 23), info['tag'])
        mapped = asyncio.run(send_two(native, console, bundle, point))
        proof = read_host(ps, info, 'final', 15)
        need(proof == dict(tag=info['tag'], sha256=DIGEST, bytes=len(BODY), no_parts=True,
                           drops=[list(p) for p in mapped], lease_revoked=True),
             f'receiver publication/cleanup proof differs: {proof}')
    finally:
        clean(info)
    print('FORWARD_AUTO_PAIR_PASS', json.dumps(proof), flush=True)


def main():
    # The embedded Python runtime drops the script directory from sys.path.
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prepare-pair', type=Path, metavar='NEW_RECEIPT', help='stage only; no console action')
    mode.add_argument('--run-visible-pair', type=Path, metavar='RECEIPT', help='requires separate exclusive-console authorization')
    mode.add_argument('--receiver-worker', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.receiver_worker:
        receiver_worker()
    elif a.prepare_pair:
        prepare_pair(a.prepare_pair)
    else:
        run_pair(a.run_visible_pair)


if __name__ == '__main__':
    main()
