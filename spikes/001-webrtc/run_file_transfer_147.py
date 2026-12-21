"""Authorized two-machine file transfer over the pinned mTLS test listener."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4

from run_dual_windows import SCP_ROOT, REMOTE_PY, HERE, bundle, command, pyexec
from direct_admission import admission_app
from scoped_tls import scoped_listener

sys.path.insert(0, str(HERE.parent / '004-desktop'))
from device_grants import DeviceGrants
from device_identity import DeviceIdentity

HOST, VIEWER = '192.168.6.2', '192.168.6.3'
GUARD = "import socket; assert socket.gethostname().lower()=='147kf-59'; "


def encode(fields):
    return (json.dumps(fields) + '\n').encode('ascii')


async def run(root):
    dest = f'{SCP_ROOT}/rc-file-{uuid4().hex}'
    worker = f'{REMOTE_PY} -B {dest}/file_admission_viewer.py'
    port = None
    fixture = root / 'fixture-2mb.bin'
    fixture.write_bytes(os.urandom(2 * 1024 * 1024))
    digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
    uploads = root / 'uploads'
    try:
        staged = await command(pyexec(GUARD + f"import io,sys,zipfile,pathlib; p=pathlib.Path('{dest}'); "
            "p.mkdir(); z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read(16000000))); z.extractall(p); "
            "assert (p/'file_admission_viewer.py').is_file(); print('STAGED')"),
            bundle(HERE / 'direct_admission.py', HERE / 'file_admission_viewer.py'), step='stage file fixture')
        assert staged == 'STAGED'
        public = bytes.fromhex(await command(pyexec(
            GUARD + f"import pathlib,sys; sys.path.insert(0,str(pathlib.Path('{dest}'))); "
            "from windows_identity import WindowsIdentity; "
            f"print(WindowsIdentity(pathlib.Path('{dest}')/'viewer.sqlite').public().hex())"), step='147 key'))
        grants_path = root / 'grants.sqlite'
        grants = DeviceGrants(grants_path)
        host = uuid4()
        identities = DeviceIdentity(grants, host)
        identities.approve(public, control=False)
        async with scoped_listener(admission_app(identities, grants,
                                                 files={'download': str(fixture), 'upload_dir': str(uploads)}),
                                   root, HOST, VIEWER, seconds=45, allow_lan=True) as (url, _, _):
            port = url.port
            base = {'url': str(url), 'host': str(host),
                    'ca': (root / 'server-tls' / 'ca.pem').read_text('ascii'),
                    'cert': (root / 'client-tls' / 'cert.pem').read_text('ascii'),
                    'key': (root / 'client-tls' / 'key.pem').read_text('ascii')}
            got = json.loads(await command(worker, encode(base | {'action': 'download', 'name': 'fixture-2mb.bin',
                                                                  'size': fixture.stat().st_size, 'sha256': digest}),
                                           step='147 download'))
            assert got['bytes'] == fixture.stat().st_size and got['first_progress'] is not None
            print('147_DOWNLOAD_BYTE_EXACT', got['bytes'], 'progress', got['first_progress'], '->',
                  got['last_progress'], flush=True)
            sent = json.loads(await command(worker, encode(base | {'action': 'upload', 'name': 'from-147.bin'}),
                                            step='147 upload'))
            landed = uploads / 'from-147.bin'
            assert landed.is_file() and landed.stat().st_size == sent['bytes']
            assert hashlib.sha256(landed.read_bytes()).hexdigest() == sent['sha256']
            assert sent['bytes'] == 1024 * 1024
            print('XJF_RECEIVED_FROM_147 sha256 matches', flush=True)
            again = json.loads(await command(worker, encode(base | {'action': 'upload_conflict', 'name': 'from-147.bin'}),
                                             step='147 duplicate upload'))
            assert again == {'conflict': 'from-147.bin', 'status': 409}
            assert hashlib.sha256(landed.read_bytes()).hexdigest() == sent['sha256']
            print('DUPLICATE_UPLOAD_CONFLICT_ORIGINAL_INTACT', flush=True)
    finally:
        validate = (f"s=socket.socket(); s.settimeout(2); assert s.connect_ex(('{HOST}',{port})) != 0; "
                    if port is not None else '')
        clean = await command(pyexec(GUARD + f"import pathlib,shutil; p=pathlib.Path('{dest}'); "
            "shutil.rmtree(p) if p.is_dir() else None; assert not p.exists(); " + validate + "print('CLEAN')"),
            step='147 file cleanup')
        assert clean == 'CLEAN'
        if port is not None:
            with socket.socket() as sock:
                sock.settimeout(1)
                assert sock.connect_ex((HOST, port)) != 0
            print('FILE_TRANSFER_CLEAN BOTH_PORTS_CLOSED', flush=True)
        assert not (root / 'server-tls' / 'leaf-key.pem').exists()
        assert not (root / 'client-tls' / 'key.pem').exists()


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-147-file'] or not __debug__:
        raise SystemExit('requires xj-f and --authorized-147-file')
    with tempfile.TemporaryDirectory(prefix='rc-file-', dir=Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch') as work:
        asyncio.run(asyncio.wait_for(run(Path(work)), 120))
    print('FILE_TRANSFER_147_PASS', flush=True)
