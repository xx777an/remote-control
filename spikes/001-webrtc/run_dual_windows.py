"""Authorized xj-f/147 test over temporary SSH loopback forwarding; no video or input."""
import asyncio
from contextlib import asynccontextmanager
from importlib.metadata import distribution
import io
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from device_proof_tls import open_proof_client, serve_proof_fixture
from signal_server import create_app

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent / '004-desktop'
sys.path.insert(0, str(DESKTOP))
from device_grants import DeviceGrants
from device_identity import DeviceIdentity
from device_proof_http import proof_app

SCP_ROOT = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch'
REMOTE_PY = 'C:/Users/Administrator/AppData/Local/Python/bin/python.exe'
SSH = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
       '-o', 'ConnectTimeout=5', '-o', 'ExitOnForwardFailure=yes', '-o', 'ForwardAgent=no',
       '-o', 'ServerAliveInterval=4', '-o', 'ServerAliveCountMax=2', '-i',
       str(Path.home() / '.ssh' / 'id_ed25519_147')]
TARGET = 'Administrator@192.168.6.3'


def bundle(*extra):
    mem = io.BytesIO()
    with ZipFile(mem, 'w', ZIP_DEFLATED) as z:
        for f in (HERE / 'device_proof_http.py', HERE / 'device_proof_tls.py', HERE / 'dual_windows_viewer.py',
                  DESKTOP / 'device_identity.py', DESKTOP / 'windows_identity.py', *extra):
            z.write(f, f.name)
        for name in ('cryptography', 'cffi', 'pycparser'):
            dist = distribution(name)
            for f in dist.files:
                if '..' not in f.parts and '__pycache__' not in f.parts:
                    source = dist.locate_file(f)
                    if source.is_file():
                        z.write(source, f.as_posix())
    return mem.getvalue()


@asynccontextmanager
async def remote(command, port=None):
    args = SSH.copy()
    if port:
        args.extend(['-R', f'127.0.0.1:{port}:127.0.0.1:{port}'])
    else:
        args.extend(['-o', 'ClearAllForwardings=yes'])
    proc = await asyncio.create_subprocess_exec(*args, TARGET, command,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        yield proc
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def command(cmd, body=b'', port=None, *, step):
    async with remote(cmd, port) as proc:
        stdout, stderr = await asyncio.wait_for(proc.communicate(body), timeout=18)
        if proc.returncode:
            # Never surface URLs, request bodies, or credential-bearing tracebacks.
            reason = 'forward failed' if b'forwarding failed' in stderr else 'remote execution failed'
            allowed = ('ModuleNotFoundError', 'ImportError', 'PermissionError', 'FileNotFoundError', 'FileExistsError',
                       'BadZipFile', 'ClientConnectorCertificateError', 'ClientConnectorError', 'TimeoutError')
            tags = ', '.join(x for x in allowed if x.encode() in stderr)
            raise RuntimeError(f'{step}: {reason} (exit {proc.returncode}; {tags or "no classified exception"})')
        return stdout.decode('ascii').strip()


def pyexec(code):
    return f'{REMOTE_PY} -B -c "{code}"'


async def run(root):
    name = 'rc-dual-' + uuid4().hex
    dest = f'{SCP_ROOT}/{name}'
    launch = f'{REMOTE_PY} -B {dest}/dual_windows_viewer.py'
    guard = "import socket; assert socket.gethostname().lower()=='147kf-59'; "
    ports = set()

    async def invoke(action, *, url=None, ca=None, **fields):
        if url:
            ports.add(url.port)
        request = {'action':action, 'url':str(url) if url else None, 'ca':ca, **fields}
        return await command(launch, (json.dumps(request) + '\n').encode(), url.port if url else None, step=action)

    try:
        staged = await command(pyexec(guard + f"import io,sys,zipfile,pathlib; p=pathlib.Path('{dest}'); "
            "p.mkdir(); z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read(16000000))); z.extractall(p); "
            "assert (p/'dual_windows_viewer.py').is_file(); print('STAGED')"), bundle(), step='stage')
        if staged != 'STAGED':
            raise RuntimeError('remote staging was not verified')
        pub = bytes.fromhex(await invoke('key'))
        host_id = uuid4()
        path = root / 'grants.sqlite'
        grants = DeviceGrants(path)
        device = DeviceIdentity(grants, host_id)
        accepted = asyncio.Queue(maxsize=1)
        async with serve_proof_fixture(proof_app(device, accepted), root / 'proof-tls') as (url, ca):
            async def proof(scope='view'):
                return await invoke('proof', url=url, ca=ca, host_id=str(host_id), scope=scope)
            assert await proof() == 'DENIED' and accepted.empty()
            peer = device.approve(pub, control=False)
            assert await proof('control') == 'DENIED' and accepted.empty()
            assert await proof() == 'PROVED'
            lease = accepted.get_nowait()
            assert (lease.peer, lease.scope) == (peer, 'view')
            assert await proof() == 'PROVED' and accepted.get_nowait() == lease
            print('147_PROOF: unapproved and control denied; same identity reconnected from fresh process', flush=True)

            host_ticket, viewer_ticket = (secrets.token_urlsafe(24) for _ in range(2))
            app = create_app(host_ticket, viewer_ticket=viewer_ticket, viewer_control=False,
                             viewer_allowed=lambda: grants.current(lease), require_tls=True)
            async with serve_proof_fixture(app, root / 'signal-tls') as (signal_url, signal_ca):
                ports.add(signal_url.port)
                async with open_proof_client(signal_url, signal_ca) as client:
                    host_params = {'role':'host', 'token':host_ticket}
                    async with client.ws_connect('/signal', params=host_params, origin=str(signal_url.origin())) as host:
                        assert await host.receive_json(timeout=2) == {'type':'waiting'}
                        async with remote(launch, signal_url.port) as viewer:
                            req = {'action':'signal', 'url':str(signal_url), 'ca':signal_ca, 'token':viewer_ticket}
                            viewer.stdin.write((json.dumps(req) + '\n').encode())
                            await viewer.stdin.drain()
                            viewer.stdin.close()
                            assert await host.receive_json(timeout=9) == {'type':'ready', 'control':False}
                            await host.send_json({'type':'offer', 'sdp':'fixture-only-offer'})
                            assert await host.receive_json(timeout=5) == {'type':'answer', 'sdp':'fixture-only-answer'}
                            assert (await asyncio.wait_for(viewer.stdout.readline(), 3)).strip() == b'VIEW_ONLY_READY'
                            DeviceGrants(path).revoke(peer)
                            assert await host.receive_json(timeout=4) == {'type':'peer-left'}
                            assert (await asyncio.wait_for(viewer.stdout.readline(), 4)).strip() == b'REVOKED'
                            assert await asyncio.wait_for(viewer.wait(), 4) == 0
                        assert await invoke('signal', url=signal_url, ca=signal_ca, token=viewer_ticket) == 'DENIED'
                print('147_WSS: synthetic offer/answer passed; idle close observed; old credential denied', flush=True)
            assert await proof() == 'DENIED' and accepted.empty()
            print('147_PROOF: revoked identity denied in a fresh process', flush=True)
    finally:
        clean = await command(pyexec(guard + f"import pathlib,shutil,socket; p=pathlib.Path('{dest}'); "
            "shutil.rmtree(p) if p.is_dir() else None; assert not p.exists(); "
            f"ports={sorted(ports)!r}; s=[socket.socket() for _ in ports]; "
            "assert all(sock.connect_ex(('127.0.0.1',port)) != 0 for sock,port in zip(s,ports)); print('CLEAN')"),
            step='cleanup')
        if clean != 'CLEAN':
            raise RuntimeError('remote cleanup unverified')
        print('147_CLEAN: staging removed and both loopback forwards closed', flush=True)


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-147'] or not __debug__:
        raise SystemExit('requires xj-f, assertions enabled, and explicit --authorized-147')
    with tempfile.TemporaryDirectory(prefix='rc-dual-', dir=Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch') as tmp:
        asyncio.run(asyncio.wait_for(run(Path(tmp)), timeout=75))
    print('DUAL_WINDOWS_PASS', flush=True)
