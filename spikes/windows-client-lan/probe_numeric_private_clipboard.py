"""Exact ZIP, real numeric broker and Win32/OLE; localhost private stations only."""
import argparse
import asyncio
from contextlib import contextmanager, suppress
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from uuid import uuid4
import zipfile

SHA = '3d33871a897f765b3e6605dc57343f04cdcb563d080ecc38a2a5d16effd95cd0'
ZIP_ROOT = 'RemoteClientLanTrial'
HERE = Path(__file__).resolve()
DESKTOP = 'ClipQA'
LOOP = '127.0.0.1'
TEXT = ('QA controller 中文\r\nTab\t🚀', 'QA controlled 回程\r\nTab\t🌏')
BASE = ('prelease-controller', 'prelease-controlled')


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def api(dll, name, restype, *argtypes):
    f = getattr(dll, name)
    f.restype, f.argtypes = restype, argtypes
    return f


def required(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


class Station:
    def __init__(self):
        u = self.u = C.WinDLL('user32', use_last_error=True)
        k = C.WinDLL('kernel32')
        self.current = api(u, 'GetProcessWindowStation', W.HANDLE)
        self.thread = api(k, 'GetCurrentThreadId', W.DWORD)
        self.desktop = api(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)
        self.info = api(u, 'GetUserObjectInformationW', W.BOOL, W.HANDLE, C.c_int,
                        W.LPVOID, W.DWORD, C.POINTER(W.DWORD))
        self.set_station = api(u, 'SetProcessWindowStation', W.BOOL, W.HANDLE)
        self.set_desktop = api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)
        self.close_station = api(u, 'CloseWindowStation', W.BOOL, W.HANDLE)
        self.open_station = api(u, 'OpenWindowStationW', W.HANDLE, W.LPCWSTR, W.BOOL, W.DWORD)

    def name(self, handle):
        name = C.create_unicode_buffer(256)
        required(self.info(handle, 2, name, C.sizeof(name), None))
        return name.value

    def visible(self, handle):
        flags = (W.DWORD * 3)()  # USEROBJECTFLAGS: two BOOLs and a DWORD
        required(self.info(handle, 1, flags, C.sizeof(flags), None))
        return bool(flags[2] & 1)

    def assert_current(self, name, desk):
        station, desktop = self.current(), self.desktop(self.thread())
        check(self.name(station) == name and not self.visible(station) and desktop == desk and
              self.name(desktop) == DESKTOP and name.casefold() != 'winsta0', 'private station guard failed')

    def externally_confirm(self, name, exists):
        # Only WINSTA_READATTRIBUTES; no WINSTA_ACCESSCLIPBOARD.
        h = self.open_station(name, False, 2)
        err = C.get_last_error()
        if h:
            try:
                check(exists and self.name(h) == name and not self.visible(h), 'unexpected station state: ' + name)
            finally:
                required(self.close_station(h))
        else:
            check(not exists and err in (2, 3, 6), f'station lookup {name}: WinError {err}')

    @contextmanager
    def private(self, name):
        old = self.current()
        create = api(self.u, 'CreateWindowStationW', W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID)
        station = required(create(name, 0, 0xF037F, None))
        create = api(self.u, 'CreateDesktopW', W.HANDLE, W.LPCWSTR, W.LPCWSTR, W.LPVOID,
                     W.DWORD, W.DWORD, W.LPVOID)
        desk = None
        try:
            required(self.set_station(station))
            desk = required(create(DESKTOP, None, None, 0, 0x1FF, None))
            required(self.set_desktop(desk))
            self.assert_current(name, desk)
            yield desk
        finally:
            # All work and clipboard destruction must finish before process exit.
            # This is a dedicated process; never switch work back to the old station.
            # The kernel closes both handles on exit (driver verifies station gone).
            check(old and station, 'missing station handles')


def report(kind, **kw):
    print('QA ' + json.dumps(dict(kind=kind, **kw), sort_keys=True), flush=True)


def guard_children(allowed):
    prefix = subprocess.list2cmdline([os.path.normcase(str(allowed))])
    def audit(event, args):
        if event in ('subprocess.Popen', 'os.system', 'os.startfile'):
            check(event == 'subprocess.Popen', 'unexpected child launch')
            actual = os.path.normcase(args[1])
            check(actual == prefix or actual.startswith(prefix + ' '), 'child launch outside scratch broker')
    sys.addaudithook(audit)


async def sidecar(bundle, root, role, settings, station, name, desktop):
    from lan_auto_identity import operator, write_private
    from lan_numeric_backend import NumericBackend
    from lan_numeric_ipc import BrokerPipe
    import lan_backend as lan
    import lan_discovery as discovery
    guard_children(bundle / 'rtc-lan-auth9.exe')
    cfg = json.loads(settings.read_bytes())
    check(settings.parent.parent == root / str(role) and cfg['numeric'] is True and
          cfg['listen'] == {'address': LOOP, 'port': 0}, 'unexpected identity fixture')
    cfg.update(channels=dict.fromkeys(lan.CHANNELS, 1), clipboard=True, audio=False, drop=False)
    config = settings.with_name('listen9-clipqa.json')
    write_private(config, json.dumps(cfg).encode('ascii'), operator())
    cfg = lan.load_config(config)
    check(cfg.numeric and cfg.clipboard and not (cfg.engine or cfg.audio or cfg.drop), 'clipboard-only profile required')
    import clipboard_file_session as files
    import clipboard_text as clip
    import clipboard_filewire as wire
    # Test helpers are fallback-only: all implementation modules are already
    # loaded from the new extraction, as is the native provider DLL.
    sys.path.append(str(HERE.parents[2] / 'tools'))
    from check_clipboard_files_lan import A, B, put, select, read_ole, read_clip, pump_owner_window
    from check_clipboard_lan import image_samples
    assets = (Path(lan.__file__), Path(sys.modules[NumericBackend.__module__].__file__),
              Path(files.__file__), Path(clip.__file__), Path(wire.__file__), files.DLL_PATH)
    check(all(asset.resolve().is_relative_to(bundle) for asset in assets), 'non-package implementation')
    report('loaded', assets={asset.relative_to(bundle).as_posix(): digest(asset) for asset in assets})
    outgoing, incoming = ((A, B), (B, A))[role]
    images = image_samples()
    station.assert_current(name, desktop)
    win = clip.WinClipboard(images=True)
    state = {'stas': 0, 'stops': 0, 'texts': 0, 'images': 0, 'offer_files': 0, 'reads': [], 'served': []}
    workers = []
    writers = []
    kernel = C.WinDLL('kernel32', use_last_error=True)
    current_process = api(kernel, 'GetCurrentProcess', W.HANDLE)()
    dup_handle = api(kernel, 'DuplicateHandle', W.BOOL, W.HANDLE, W.HANDLE, W.HANDLE,
                     C.POINTER(W.HANDLE), W.DWORD, W.BOOL, W.DWORD)
    same_object = api(C.WinDLL('kernelbase', use_last_error=True), 'CompareObjectHandles', W.BOOL, W.HANDLE, W.HANDLE)
    close_handle = api(kernel, 'CloseHandle', W.BOOL, W.HANDLE)
    original_win = clip.WinClipboard
    original_broker_start = BrokerPipe.start
    broker = None
    class GuardedWin(original_win):
        def __init__(self, *args, **kwargs):
            station.assert_current(name, desktop)
            super().__init__(*args, **kwargs)
    class ObservedSTA(files.ClipboardSTA):
        def __init__(self, *args, **kwargs):
            station.assert_current(name, desktop)
            super().__init__(*args, **kwargs)
            check(self.desktop == desktop, 'production STA desktop mismatch')
            # Keep a distinct reference to the event for identity comparison:
            # a freed numeric handle can immediately be recycled for another object.
            witness = W.HANDLE()
            required(dup_handle(current_process, self.wake, current_process, C.byref(witness), 0, False, 2))
            workers.append((self.worker, self.wake, witness))
            state['stas'] += 1
            self.ready.add_done_callback(self.after_start)
        def after_start(self, future):
            future.result()
            report('sta_ready')
        async def close(self):
            try:
                await super().close()
            except asyncio.CancelledError:
                report('sta_close_cancelled', alive=self.worker.is_alive())
                raise
            else:
                state['stops'] += 1
    class ObservedChannel(files.FileChannel):
        def __init__(self, reader, writer, **kwargs):
            super().__init__(reader, writer, **kwargs)
            writers.append(writer)

        async def send(self, value=None, *, file=False):
            if isinstance(value, str) and not file:
                state['texts'] += 1
            elif isinstance(value, bytes) and not file:
                state['images'] += 1
            elif file and value[0] == 'offer' and value[2]:
                state['offer_files'] += 1
            elif file and value[0] == 'read':
                state['reads'].append(value[-1])
            elif file and value[0] == 'data':
                state['served'].append(len(value[-1]))
            await super().send(value, file=file)
    clip.WinClipboard = GuardedWin
    files.ClipboardSTA, files.FileChannel = ObservedSTA, ObservedChannel

    async def observe_broker(executable, *args):
        nonlocal broker
        broker = await original_broker_start(executable, *args)
        report('broker_start', pid=broker.process.pid, sha256=digest(Path(executable)))
        return broker
    BrokerPipe.start = staticmethod(observe_broker)
    routes = root / 'routes'
    async def discover(*, code, address, port):
        check(address == LOOP, 'non-loopback discovery bind')
        transport = await discovery.start(code=code, address=address, port=port, discovery_port=0)
        ip, udp = transport.get_extra_info('sockname')
        check(ip == LOOP, 'non-loopback discovery socket')
        report('endpoints', tcp=port, udp=udp)
        route = routes / code
        route.write_text(str(udp), encoding='ascii')
        def close():
            transport.close()
            route.unlink()
        return SimpleNamespace(close=close)
    async def resolve(code, *, listen_address, timeout):
        check(listen_address == LOOP and code.isascii() and code.isdigit() and len(code) == 9, 'fixture route')
        udp = int((routes / code).read_text(encoding='ascii'))
        result = await discovery.resolve(code, listen_address=LOOP, timeout=timeout, target=(LOOP, udp))
        check(result and result[0] == LOOP, 'discovery escaped loopback')
        return result
    cfg.discovery = SimpleNamespace(start=discover, resolve=resolve)

    def unicode_bytes(s):
        return s.encode('utf-16-le') + bytes(2)
    def text_is(text, remote):
        data = unicode_bytes(text)
        if remote:
            return win.available(win.no_monitor) and read_clip(win, win.TEXT, len(data)) == data
        if win.available(win.marker) or not win.open(win.hwnd):
            return False
        try:
            handle = win.get(win.TEXT)
            if not handle or win.size(handle) < len(data):
                return False
            ptr = required(win.lock(handle))
            try:
                return C.string_at(ptr, len(data)) == data
            finally:
                win.unlock(handle)
        finally:
            win.close()

    async def wait_until(f, label):
        async with asyncio.timeout(10):
            while not f():
                await asyncio.sleep(.025)
        return label

    class ObservedBackend(NumericBackend):
        async def receipt(self, msg):
            if msg['event'] in ('offer', 'attach_failed'):
                report('broker_receipt', event=msg['event'], slot=msg.get('type'))
            await super().receipt(msg)

        async def settle(self, lease):
            await super().settle(lease)
            if lease and not self.stopping:
                report('lease_retired', ok=(lease.closed and lease.token is None and not lease.children and
                       self.lease is None and not self.clipboard_streams))

        async def command(self, words):
            if len(words) != 2 or words[0] != 'QA':
                await super().command(words)
                return
            station.assert_current(name, desktop)
            task = words[1]
            details = {}
            if task == 'baseline':
                check(not any(win.available(fmt) for fmt in (win.TEXT, win.DIB, win.DIBV5, win.FILES,
                      win.marker, win.file_descriptor)), 'new station clipboard not empty')
                put(win, win.TEXT, unicode_bytes(BASE[role]))
                check(text_is(BASE[role], False), 'private seeded baseline did not stick')
            elif task == 'reset':
                check(self.lease is None and len(workers) == 1 and not workers[0][2].value,
                      'prior session was not inspected before resetting')
                workers.clear()
                writers.clear()
                state.update(stas=0, stops=0, texts=0, images=0, offer_files=0, reads=[], served=[])
                put(win, win.TEXT, unicode_bytes(BASE[role]))
            elif task == 'quiet':
                check(text_is(BASE[role], False) and state['texts'] == state['images'] == 0, 'pre-lease clipboard replay')
            elif task == 'seed-text':
                put(win, win.TEXT, unicode_bytes(TEXT[role]))
            elif task == 'read-text':
                await wait_until(lambda: text_is(TEXT[1-role], True), task)
                details = {'utf16_bytes': len(unicode_bytes(TEXT[1-role])), 'no_monitor': True}
            elif task == 'seed-image':
                put(win, (win.DIB, win.DIBV5)[role], images[role])
            elif task == 'read-image':
                fmt, data = (win.DIB, win.DIBV5)[1-role], images[1-role]
                await wait_until(lambda: read_clip(win, fmt, len(data)) == data, task)
                check(win.available(win.no_monitor), 'image missing monitor exclusion marker')
                check(win.open(win.hwnd), 'cannot enumerate received image formats')
                try:
                    it = win.enumerate(0)
                    while it and it not in (win.DIB, win.DIBV5):
                        it = win.enumerate(it)
                    check(it == fmt, 'expected native DIB variant, not synthesized conversion')
                finally:
                    win.close()
                details = {'bytes': len(data), 'format': ('CF_DIB', 'CF_DIBV5')[1-role],
                           'sha256': hashlib.sha256(data).hexdigest()}
            elif task == 'seed-files':
                select(win, settings.parent, outgoing)
                check(win.available(win.FILES) and not win.available(win.marker), 'CF_HDROP seed missing')
            elif task == 'describe-files':
                await wait_until(lambda: win.available(win.marker) and win.available(win.file_descriptor), task)
                check(not win.available(win.FILES) and win.available(win.no_monitor), 'not a remote virtual provider')
                check(not state['reads'], 'clipboard requested file bytes before descriptor test')
                await asyncio.to_thread(read_ole, desktop, incoming, False)
                check(not state['reads'], 'descriptor lookup requested file bytes')
                details = {'files': [(n, len(data)) for n, data in incoming], 'body_requests': 0}
            elif task == 'read-files':
                await asyncio.to_thread(read_ole, desktop, incoming, True)
                check(sum(state['reads']) == sum(len(d) for _, d in incoming) and
                      all(0 < size <= wire.CHUNK for size in state['reads']) and len(state['reads']) > 1,
                      'OLE range requests differed from file sizes')
                details = {'ranges': list(state['reads']), 'sha256': [hashlib.sha256(data).hexdigest() for _, data in incoming]}
            elif task == 'abort-clipboard':
                check(self.lease is not None and self.active(self.lease) and self.lease.published and len(writers) == 1,
                      'abort must target only the current test clipboard transport')
                writers[0].transport.abort()
            elif task in ('revoked', 'lost'):
                lease = self.lease
                if task == 'lost':
                    check(lease is not None and self.active(lease) and lease.published, 'clipboard loss ended the lease')
                    await wait_until(lambda: not lease.children, 'clipboard task still active after transport abort')
                    check(self.active(lease), 'lease ended during clipboard recovery')
                else:
                    check(lease is None, 'lease is still present after revocation')
                check(not self.clipboard_streams and len(workers) == state['stas'] == 1,
                      'unexpected lease or clipboard handoff state')
                worker, wake, witness = workers[0]
                await wait_until(lambda: not worker.is_alive(), 'STA still alive after revocation')
                wake_handle_open = bool(same_object(wake, witness))
                required(close_handle(witness))
                witness.value = None
                check(not win.available(win.marker) and not win.available(win.file_descriptor), 'virtual provider survived revocation')
                check(win.available(win.FILES) == (role == 1), 'local CF_HDROP incorrectly changed during revocation')
                details = {'provider_removed': True, 'local_hdrop_preserved': role == 1,
                           'sta_thread_exited': True, 'sta_close_returned': state['stops'] == 1,
                           'wake_handle_open': wake_handle_open}
            elif task == 'stats':
                details = dict(state)
            else:
                raise ValueError('unknown QA command: ' + task)
            report('action', action=task, **details)

    pump = asyncio.create_task(pump_owner_window())
    try:
        await ObservedBackend(cfg).run()
        check(broker and broker.process.returncode == 0, 'packaged broker did not exit cleanly')
        report('broker_exit', pid=broker.process.pid, rc=broker.process.returncode)
    finally:
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        for _, _, witness in workers:
            if witness.value:
                required(close_handle(witness))
        station.assert_current(name, desktop)
        check(win.destroy(win.hwnd), 'fixture HWND teardown')


async def driver(bundle, root, repeat_after_abort):
    (root / 'routes').mkdir()
    runtime = bundle / 'runtime/python.exe'
    station_api = Station()
    names = ['RTCClipQA-' + uuid4().hex for _ in range(2)]
    children, codes, trace, endpoints = [], [], [[], []], []
    environments = {k: v for k, v in os.environ.items() if not k.upper().startswith(('RTC_', 'RTC9_', 'PYTHON'))}
    environments.update({k: str(root) for k in ('TMP', 'TEMP', 'TMPDIR', 'LOCALAPPDATA', 'APPDATA')})

    async def read(i, stdout):
        raw = await stdout.readline()
        check(raw, f'role {i} unexpected EOF')
        msg = raw.decode('ascii').strip()
        row = json.loads(msg[3:]) if msg.startswith('QA ') else {'kind': 'ui', 'words': msg.split()}
        trace[i].append(row)
        print(json.dumps(dict(role=i, **row), sort_keys=True), flush=True)
        if row['kind'] == 'endpoints':
            endpoints.append((row['tcp'], row['udp']))
        return row

    async def expect(i, kind, match=None):
        def matched(row):
            return row['kind'] == kind and (match is None or match(row))
        first = next((r for r in trace[i] if matched(r) and not r.get('consumed')), None)
        async with asyncio.timeout(14):
            while first is None:
                row = await read(i, children[i].stdout)
                check(not (row['kind'] == 'ui' and row['words'][0] in ('ERROR', 'FATAL')), f'backend {i}: {row}')
                if matched(row):
                    first = row
        first['consumed'] = True
        return first

    async def send(i, raw):
        children[i].stdin.write(raw)
        await children[i].stdin.drain()

    async def command(i, text):
        await send(i, text.encode('ascii') + bytes([10]))

    async def action(i, task):
        await command(i, 'QA ' + task)
        return await expect(i, 'action', lambda r: r['action'] == task)

    async def ui(i, event):
        return (await expect(i, 'ui', lambda r: r['words'][0] == event))['words'][1:]

    async def refused(port):
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(LOOP, port), 6)
        except ConnectionRefusedError:
            return
        except TimeoutError as exc:
            raise RuntimeError(f'timed out verifying loopback TCP {port}; no refusal observed') from exc
        writer.close()
        await writer.wait_closed()
        raise RuntimeError(f'loopback TCP {port} still listening')

    async def approve(expected_view_gen, precommit=None):
        await command(0, f'CONNECT {expected_view_gen} {codes[1]} -')
        host_gen, comparison, host_receipt = await ui(1, 'REQUEST')
        view_gen, other, view_receipt = await ui(0, 'VERIFY')
        check(comparison == other and len(comparison) == 26 and view_gen == str(expected_view_gen),
              'numeric approval mismatch')
        for i, generation, receipt in ((1, host_gen, host_receipt), (0, view_gen, view_receipt)):
            await command(i, f'CONFIRM {generation} {receipt} {comparison}')
        check(await ui(1, 'HOST_PREPARE') == [host_gen], 'controlled prepare')
        await command(1, f'HOST_READY {host_gen}')
        prep = await ui(0, 'VIEW_PREPARE')
        check(prep[0] == view_gen and prep[4:6] == [codes[1], pins[1]], 'controller prepare identity')
        if precommit:
            await precommit()
        await command(0, f'VIEW_READY {view_gen}')
        check((await ui(1, 'HOST'))[:3] == [host_gen, codes[0], pins[0]], 'controlled commit identity')
        check(await ui(0, 'VIEW') == prep, 'view commit differs from prepare')
        for i in range(2):
            await expect(i, 'sta_ready')
        return host_gen, view_gen, list(map(int, prep[1:4]))

    try:
        for i in range(2):
            station_api.externally_confirm(names[i], False)
            profile = root / str(i)
            profile.mkdir()
            cmd = [str(runtime), '-I', '-B', str(bundle / 'lan_auto_identity.py'), LOOP, str(profile), '--numeric']
            code, settings = subprocess.check_output(cmd, cwd=bundle, env=environments, timeout=10).decode('utf-8').splitlines()
            codes.append(code)
            children.append(await asyncio.create_subprocess_exec(str(runtime), '-I', '-B', str(HERE), '--worker',
                          str(bundle), str(root), str(i), settings, names[i], cwd=bundle,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=dict(environments, RTC_LAN_DEVICE_NAME=('controller xj-f QA', 'controlled xj-f QA')[i])))
        for i in range(2):
            preflight = await expect(i, 'preflight')
            check(preflight['station'] == names[i] and preflight['desktop'] == DESKTOP and not preflight['visible'] and
                  preflight['pid'] == children[i].pid, 'independent role preflight mismatch')
            station_api.externally_confirm(names[i], True)
        report('preflight_gate', private_stations=names, desktop=DESKTOP, no_clipboard_calls_before_gate=True)
        for i in range(2):
            await send(i, b'1')
        pins = [(await ui(i, 'READY'))[0] for i in range(2)]
        check(len(set(codes)) == len(set(pins)) == 2 and all(c.isdigit() and len(c) == 9 for c in codes), 'identity collision')
        # Designate role 0 as controller, role 1 as controlled.
        for i in range(2):
            await action(i, 'baseline')
        async def precommit():
            for i in range(2):
                early = await action(i, 'stats')
                check(early['stas'] == 0 and not any(r['kind'] == 'broker_receipt' for r in trace[i]),
                      'pre-commit clipboard activity')

        host_gen, view_gen, proxies = await approve(2, precommit)
        await asyncio.sleep(.35)
        for i in range(2):
            await action(i, 'quiet')
        for kind in ('text', 'image'):
            for i in range(2):
                await action(i, 'seed-' + kind)
                await action(1-i, 'read-' + kind)
        # Finish all reads on the first offer before replacing the source selection.
        for i in range(2):
            await action(i, 'seed-files')
            await action(1-i, 'describe-files')
            stats = await action(i, 'stats')
            check(not stats['served'], 'sender served bytes before paste/stream Read')
            await action(1-i, 'read-files')
        await asyncio.sleep(.25)
        for i in range(2):
            stats = await action(i, 'stats')
            check(stats['stas'] == stats['texts'] == stats['images'] == stats['offer_files'] == 1 and
                  stats['served'] and all(n > 0 for n in stats['served']), 'duplicate/echoed payload or empty source range')
        receipts = [r for rows in trace for r in rows if r['kind'] == 'broker_receipt']
        check(len(receipts) == 1 and receipts[0]['event'] == 'offer' and receipts[0]['slot'] == 3,
              'expect exactly one actual Go clipboard attachment, no other channels')
        await command(1, f'END {host_gen}')
        revoked = []
        for i, generation in ((0, view_gen), (1, host_gen)):
            check(await ui(i, 'CLOSED') == [generation], 'CLOSED generation')
            check((await expect(i, 'lease_retired'))['ok'], 'lease teardown incomplete')
            revoked.append(await action(i, 'revoked'))
        await asyncio.gather(*(refused(port) for port in proxies))
        lost = []
        proxy_checks = len(proxies)
        if repeat_after_abort:
            for i in range(2):
                check(revoked[i]['sta_close_returned'] and not revoked[i]['wake_handle_open'], 'first lease leaked')
                await action(i, 'reset')
            second_host, second_view, second_proxies = await approve(4)
            check(second_host != host_gen, 'reused host generation')
            await asyncio.sleep(.35)
            for i in range(2):
                await action(i, 'quiet')
            await action(0, 'seed-text')
            await action(1, 'read-text')
            for i in range(2):
                await action(i, 'seed-files')
                await action(1-i, 'describe-files')
            await action(0, 'abort-clipboard')
            for i in range(2):
                lost.append(await action(i, 'lost'))
                check(lost[-1]['sta_close_returned'], 'attachment lost without finishing STA cleanup')
            await command(1, f'END {second_host}')
            for i, generation in ((0, second_view), (1, second_host)):
                check(await ui(i, 'CLOSED') == [generation], 'second CLOSED generation')
                check((await expect(i, 'lease_retired'))['ok'], 'second lease teardown incomplete')
            await asyncio.gather(*(refused(port) for port in second_proxies))
            proxy_checks += len(second_proxies)
        for i in range(2):
            await command(i, 'QUIT')
        for i in range(2):
            await expect(i, 'broker_exit')
        for i, proc in enumerate(children):
            out, err = await asyncio.wait_for(proc.communicate(), 8)
            check(proc.returncode == 0 and not out and not err, f'role {i} exit {proc.returncode}: {out!r} {err!r}')
            station_api.externally_confirm(names[i], False)
        check(len(endpoints) == 2 and not list((root / 'routes').iterdir()), 'discovery teardown')
        await asyncio.gather(*(refused(tcp) for tcp, _ in endpoints))
        for tcp, udp in endpoints:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((LOOP, udp))
        report('verified', private_stations_removed=2, tcp_refused=proxy_checks+len(endpoints), udp_rebound=len(endpoints),
               both_directions=['CF_UNICODETEXT', 'CF_DIB/CF_DIBV5', 'CF_HDROP to OLE IStream'], revoked=True,
               wake_events_open_after_revocation=[i for i, row in enumerate(revoked) if row['wake_handle_open']],
               second_lease_abrupt_clipboard=bool(lost),
               wake_events_open_after_abrupt=[i for i, row in enumerate(lost) if row['wake_handle_open']])
    finally:
        for i, proc in enumerate(children):
            if proc.returncode is None:
                with suppress(OSError, RuntimeError):
                    await command(i, 'QUIT')
        for i, proc in enumerate(children):
            if proc.returncode is None:
                try:
                    out, err = await asyncio.wait_for(proc.communicate(), 5)
                except TimeoutError:
                    proc.kill()
                    out, err = await proc.communicate()
                print(f'QA cleanup role={i} rc={proc.returncode} stdout={out!r} stderr={err!r}', file=sys.stderr, flush=True)


def launch(archive, log, sha256, repeat_after_abort):
    import win32api
    import win32job
    check(digest(archive) == sha256, 'pinned archive SHA-256 mismatch')
    check(not log.exists(), 'choose a new log path')
    root = None
    proof = {'archive': archive.name, 'archive_sha256': sha256, 'machine': socket.gethostname()}
    try:
        with tempfile.TemporaryDirectory(prefix='n9clip-', dir=os.environ['TMPDIR']) as scratch:
            root = Path(scratch)
            proof['scratch'] = str(root)
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
                check(len(names) == len(set(names)) == 201, 'unexpected member count')
                for member in names:
                    p = PurePosixPath(member)
                    check(p.parts[0] == ZIP_ROOT and '..' not in p.parts and ':' not in member and chr(92) not in member,
                          'unsafe zip entry')
                    check(not any(t in p.name.lower() for t in ('fixture', 'probe_', 'test_', 'check_clipboard')),
                          'QA fixture packaged')
                proof['verified_members'] = len(names)
                z.extractall(root)
            bundle = root / ZIP_ROOT
            runtime = bundle / 'runtime/python.exe'
            proof['runtime_sha256'] = digest(runtime)
            job = win32job.CreateJobObject(None, '')
            info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
            proc = None
            out = err = b''
            try:
                args = [str(runtime), '-I', '-B', str(HERE), '--driver', str(bundle), str(root)]
                if repeat_after_abort:
                    args.append('--repeat-after-abort')
                proc = subprocess.Popen(args, cwd=bundle, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                handle = win32api.OpenProcess(0x0101, False, proc.pid)
                try:
                    win32job.AssignProcessToJobObject(job, handle)
                finally:
                    handle.Close()
                out, err = proc.communicate(input=b'1', timeout=110)
                proof['active_job_processes'] = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']
            finally:
                job.Close()
                if proc is not None:
                    if proc.poll() is None:
                        proc.kill()
                        out, err = proc.communicate(timeout=10)
                    proof.update(returncode=proc.returncode, stdout=out.decode('utf-8', 'replace'), stderr=err.decode('utf-8', 'replace'))
    finally:
        proof['scratch_removed'] = root is not None and not root.exists()
        log.write_text(json.dumps(proof, indent=2, ensure_ascii=True), encoding='ascii')
    print(proof['stdout'], end='')
    if proof['stderr']:
        print(proof['stderr'], end='', file=sys.stderr)
    check(proof['returncode'] == 0 and not proof['stderr'] and proof['scratch_removed'] and
          proof['active_job_processes'] == 0, 'QA failed; see ' + str(log))
    summary = next(json.loads(line[3:]) for line in proof['stdout'].splitlines() if line.startswith('QA {') and
                   json.loads(line[3:])['kind'] == 'verified')
    print('Exact-archive private clipboard verified; evidence:', log)
    if summary['wake_events_open_after_revocation'] or summary['wake_events_open_after_abrupt']:
        print('Cleanup defect: wake event(s) survived revocation or abrupt clipboard loss.', file=sys.stderr)
        return 1
    return 0


def main():
    args = sys.argv[1:]
    if args[:1] in (['--worker'], ['--driver']):
        bundle, root = map(Path, args[1:3])
        check(bundle.parent == root and bundle.name == ZIP_ROOT and root.name.startswith('n9clip-') and
              Path(sys.executable).resolve() == (bundle / 'runtime/python.exe').resolve(), 'must run from exact archive extraction')
        if args[0] == '--driver':
            check(os.read(sys.stdin.fileno(), 1) == b'1', 'job not armed')
            asyncio.run(driver(bundle, root, args[3:] == ['--repeat-after-abort']))
        else:
            role, settings, name = int(args[3]), Path(args[4]), args[5]
            st = Station()
            check(name.startswith('RTCClipQA-') and len(name) == 42, 'invalid private name')
            with st.private(name) as desktop:
                report('preflight', pid=os.getpid(), station=name, desktop=st.name(desktop), visible=st.visible(st.current()))
                check(os.read(sys.stdin.fileno(), 1) == b'1', 'private station gate not armed')
                st.assert_current(name, desktop)
                sys.path.insert(0, str(bundle))
                asyncio.run(sidecar(bundle, root, role, settings, st, name, desktop))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--sha256', default=SHA, help='required SHA-256 of a different candidate')
    parser.add_argument('--repeat-after-abort', action='store_true', help='test a second lease in the same processes and abort only its clipboard')
    options = parser.parse_args()
    return launch(options.archive.resolve(strict=True), options.log.resolve(), options.sha256, options.repeat_after_abort)


if __name__ == '__main__':
    raise SystemExit(main())
