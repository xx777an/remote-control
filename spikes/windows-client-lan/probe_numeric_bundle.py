"""Exercise the real numeric child, Python sidecar and all three primary streams from an extracted bundle.

Only ephemeral loopback listeners, scratch Windows identities, and synthetic data.
"""
import argparse
import asyncio
import base64
from contextlib import suppress
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

LOOPBACK = '127.0.0.1'


def fixture_sidecar(bundle, folder, settings):
    # Allocate independent UDP ports on one machine, but keep the actual UDP
    # resolver, go.exe TLS/admission and Python attachment paths unchanged.
    from types import SimpleNamespace
    sys.path.insert(0, str(bundle))
    import lan_backend
    import lan_discovery
    from lan_auto_identity import operator, write_private

    cfg = json.loads(settings.read_bytes())
    if cfg.get('numeric') is not True or cfg['listen']['address'] != LOOPBACK:
        raise SystemExit('numeric loopback fixture required')
    echo = int(os.environ['RTC9_FIXTURE_ECHO'])
    for name in ('audio', 'clipboard', 'drop'):
        cfg[name] = False
    cfg['channels'] = dict.fromkeys(('http', 'input', 'cursor'), echo)
    fixture = settings.with_name('numeric-fixture.json')
    write_private(fixture, json.dumps(cfg).encode('ascii'), operator())

    async def start(*, code, address, port):
        listener = await lan_discovery.start(code=code, address=address, port=port, discovery_port=0)
        record = folder / code
        record.write_text(str(listener.get_extra_info('sockname')[1]), encoding='ascii')
        def close():
            listener.close()
            record.unlink(missing_ok=True)
        return SimpleNamespace(close=close)

    async def resolve(code, *, listen_address, timeout):
        udp = int((folder / code).read_text(encoding='ascii'))
        return await lan_discovery.resolve(code, listen_address=listen_address, timeout=timeout,
                                           target=(LOOPBACK, udp))

    sys.modules['lan_discovery'] = SimpleNamespace(start=start, resolve=resolve)
    sys.argv = [str(bundle / 'lan_backend.py'), str(fixture)]
    return lan_backend.main()


async def check(bundle, scratch, *, runtime=None):
    source = runtime is not None
    runtime = runtime or bundle / 'runtime/python.exe'
    script = bundle / 'lan_auto_identity.py'
    required = (runtime, script, bundle / 'rtc-lan-auth9.exe', bundle / 'lan_numeric_backend.py')
    if not all(p.is_file() for p in required):
        raise FileNotFoundError('requires an extracted numeric bundle and compiled broker')
    with tempfile.TemporaryDirectory(prefix='rtc9-bundle-', dir=scratch) as work:
        root = Path(work)
        hits = asyncio.Queue()
        children = []

        async def echo(reader, writer):
            try:
                hits.put_nowait('opened')
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
                hits.put_nowait('closed')

        async def send(child, text):
            child.stdin.write(text.encode('ascii') + bytes([10]))
            await child.stdin.drain()

        async def event(child, expected):
            raw = await asyncio.wait_for(child.stdout.readline(), 20)
            parts = raw.decode('ascii').split()
            if not parts or parts[0] != expected:
                # Do not print actual values from approval/credential paths.
                raise AssertionError('expected ' + expected + ', observed ' + (parts[0] if parts else 'EOF'))
            return parts[1:]

        echo_server = await asyncio.start_server(echo, LOOPBACK, 0)
        try:
            codes, pins = [], []
            for index, name in enumerate(('fixture station A', 'fixture station B')):
                profile = root / str(index)
                profile.mkdir()
                cmd = [str(runtime), '-B', '-I', str(script), LOOPBACK, str(profile), '--numeric']
                receipt = await asyncio.to_thread(subprocess.check_output, cmd, timeout=12, cwd=bundle)
                code, settings = receipt.decode('utf-8').splitlines()
                codes.append(code)
                proc = await asyncio.create_subprocess_exec(str(runtime), '-B', '-I', str(Path(__file__).resolve()),
                            '--fixture', str(bundle), str(root), settings, cwd=bundle, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ,
                            RTC_LAN_DEVICE_NAME=name, RTC9_FIXTURE_ECHO=str(echo_server.sockets[0].getsockname()[1])))
                children.append(proc)
                pin, = await event(proc, 'READY')
                pins.append(pin)
            assert len(set(codes)) == 2 and all(len(code) == 9 and code.isascii() and code.isdigit() for code in codes)
            assert len(set(pins)) == 2

            generations = [0, 0]
            async def admit(controller, host, password='-'):
                generations[controller] += 2
                g = generations[controller]
                await send(children[controller], f'CONNECT {g} {codes[host]} {password}')
                return str(g)

            async def prepare(controller, host):
                first, second = children[controller], children[host]
                hg, = await event(second, 'HOST_PREPARE')
                await send(second, f'HOST_READY {hg}')
                vg, *view = await event(first, 'VIEW_PREPARE')
                assert int(vg) == generations[controller] and int(hg) % 2 == 1
                assert view[3:5] == [codes[host], pins[host]] and hits.empty()
                return hg, vg, view

            async def exercise(controller, host):
                first, second = children[controller], children[host]
                hg, vg, prepared = await prepare(controller, host)
                await send(first, f'VIEW_READY {vg}')
                rec = await event(second, 'HOST')
                assert rec[:3] == [hg, codes[controller], pins[controller]]
                actual, *view = await event(first, 'VIEW')
                assert actual == vg and view == prepared
                assert base64.b64decode(view[5]) == f'fixture station {"AB"[host]}'.encode('ascii')
                sockets = []
                try:
                    for stream in view[:3]:
                        sockets.append(await asyncio.open_connection(LOOPBACK, int(stream)))
                    for number, (rd, wr) in enumerate(sockets):
                        value = bytes([0, 254, number])
                        wr.write(value)
                        await wr.drain()
                        assert await asyncio.wait_for(rd.readexactly(3), 8) == value
                        assert await asyncio.wait_for(hits.get(), 8) == 'opened'
                    await send(second, f'END {hg}')
                    assert await event(second, 'CLOSED') == [hg]
                    assert await event(first, 'CLOSED') == [vg]
                    for rd, _ in sockets:
                        with suppress(ConnectionResetError):
                            assert await asyncio.wait_for(rd.read(), 5) == b''
                        assert await asyncio.wait_for(hits.get(), 5) == 'closed'
                finally:
                    for _, wr in sockets:
                        wr.close()
                        with suppress(OSError):
                            await wr.wait_closed()

            await send(children[1], 'PASSWORD 1 012345')
            assert await event(children[1], 'PASSWORD_APPLIED') == ['1', '1']
            assert list((root / '1').glob('**/registration.dpapi'))
            vg = await admit(0, 1, '112345')
            assert await event(children[0], 'ERROR') == [vg, 'NOT_ADMITTED']
            assert await event(children[0], 'CLOSED') == [vg]
            assert hits.empty()

            # Abort a prepared viewer before it acknowledges viability. A real
            # local socket can queue on the prepared proxy, but no sink opens.
            await admit(0, 1, '012345')
            hg, vg, prepared = await prepare(0, 1)
            rd, wr = await asyncio.open_connection(LOOPBACK, int(prepared[0]))
            try:
                wr.write(b'not forwarded'); await wr.drain()
                await send(children[0], f'END {vg}')
                assert await event(children[0], 'CLOSED') == [vg]
                assert await event(children[1], 'CLOSED') == [hg]
                with suppress(ConnectionResetError):
                    assert await asyncio.wait_for(rd.read(), 5) == b''
                assert hits.empty() and not list(root.glob('**/peer-*.pin'))
            finally:
                wr.close()
                with suppress(OSError):
                    await wr.wait_closed()
            await admit(0, 1, '012345')
            await exercise(0, 1)

            await send(children[0], 'PASSWORD 1 -')
            assert await event(children[0], 'PASSWORD_APPLIED') == ['1', '0']
            vg = await admit(1, 0)
            hg, _, serial = await event(children[0], 'REQUEST')
            assert (await event(children[1], 'VERIFY'))[0] == vg and hits.empty()
            await send(children[0], f'REJECT {hg} {serial}')
            assert await event(children[0], 'CLOSED') == [hg]
            assert await event(children[1], 'ERROR') == [vg, 'NOT_ADMITTED']
            assert await event(children[1], 'CLOSED') == [vg]
            assert hits.empty()
            vg = await admit(1, 0)
            hg, host_code, serial = await event(children[0], 'REQUEST')
            gv, view_code, other = await event(children[1], 'VERIFY')
            assert gv == vg and view_code == host_code and len(host_code) == 26 and hits.empty()
            await send(children[0], f'CONFIRM {hg} {serial} {view_code}')
            await send(children[1], f'CONFIRM {vg} {other} {host_code}')
            await exercise(1, 0)
        finally:
            for child in children:
                if child.returncode is None:
                    with suppress(OSError):
                        await send(child, 'QUIT')
                    try:
                        _, error = await asyncio.wait_for(child.communicate(), 8)
                    except TimeoutError:
                        child.kill()
                        await child.communicate()
                        raise
                    if child.returncode or error:
                        raise RuntimeError('numeric backend did not exit cleanly')
            echo_server.close()
            await echo_server.wait_closed()
        mode = 'SOURCE' if source else 'BUNDLE'
        print(f'NUMERIC_{mode}_LOOPBACK_PASS roles=2 approval_and_password=1 channels=3 revoke=2 prepared_cancel=1')


def main():
    if sys.argv[1:2] == ['--fixture'] and len(sys.argv) == 5:
        return fixture_sidecar(*map(Path, sys.argv[2:]))
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('bundle', type=Path)
    p.add_argument('--scratch', type=Path, default=os.environ.get('TMPDIR'))
    p.add_argument('--source-broker', type=Path, help='use this local test executable and stage source instead of an extracted ZIP')
    args = p.parse_args()
    if args.scratch is None:
        p.error('specify --scratch or TMPDIR')
    scratch = args.scratch.resolve(strict=True)
    source = args.bundle.resolve(strict=True)
    if args.source_broker:
        with tempfile.TemporaryDirectory(prefix='n9-', dir=scratch) as directory:
            stage = Path(directory)
            names = ('lan_backend.py', 'lan_auto_identity.py', 'lan_auto_auth.py', 'lan_discovery.py',
                     'lan_numeric_backend.py', 'lan_numeric_bridge.py', 'lan_numeric_ipc.py', 'lan_numeric_state.py')
            for name in names:
                shutil.copyfile(source / name, stage / name)
            shutil.copyfile(args.source_broker.resolve(strict=True), stage / 'rtc-lan-auth9.exe')
            asyncio.run(check(stage, scratch, runtime=Path(sys.executable)))
    else:
        asyncio.run(check(source, scratch))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
