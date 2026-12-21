"""Authorized one-shot 147 direct device proof and WSS acceptance with fixed messages."""
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4

from run_dual_windows import (SCP_ROOT, REMOTE_PY, HERE, DESKTOP, bundle, command, pyexec, remote,
                              DeviceGrants, DeviceIdentity)
from direct_admission import admission_app
from scoped_tls import scoped_listener

HOST, VIEWER = '192.168.6.2', '192.168.6.3'
GUARD = "import socket; assert socket.gethostname().lower()=='147kf-59'; "


def encode(fields):
    return (json.dumps(fields) + '\n').encode('ascii')


async def ask_operator(public, seconds=120):
    proc = await asyncio.create_subprocess_exec(sys.executable, str(DESKTOP / 'operator_approval.py'),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        verdict, _ = await asyncio.wait_for(proc.communicate(encode({'public':public.hex(), 'seconds':seconds})), seconds + 5)
        if proc.returncode == 0 and verdict.strip() in (b'APPROVED_VIEW', b'DENIED', b'CLOSED', b'EXPIRED'):
            return verdict.strip().decode('ascii')
        return 'PROMPT_FAILED'
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def run(root, *, interactive=False):
    dest = f'{SCP_ROOT}/rc-direct-pair-{uuid4().hex}'
    worker = f'{REMOTE_PY} -B {dest}/direct_admission_viewer.py'
    port = None
    try:
        staged = await command(pyexec(GUARD + f"import io,sys,zipfile,pathlib; p=pathlib.Path('{dest}'); "
            "p.mkdir(); z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read(16000000))); z.extractall(p); "
            "assert (p/'direct_admission_viewer.py').is_file(); print('STAGED')"),
            bundle(HERE / 'direct_admission.py', HERE / 'direct_admission_viewer.py'), step='stage direct pairing')
        assert staged == 'STAGED'
        public = bytes.fromhex(await command(worker, encode({'action':'key'}), step='147 device key'))
        assert 1 <= len(public) <= 128
        if interactive:
            decision = await ask_operator(public)
            if decision != 'APPROVED_VIEW':
                print(f'OPERATOR_NOT_APPROVED {decision} NO_PORT_OPENED', flush=True)
                return False
        host = uuid4()
        grants_path = root / 'grants.sqlite'
        grants = DeviceGrants(grants_path)
        identities = DeviceIdentity(grants, host)
        async with scoped_listener(admission_app(identities, grants), root, HOST, VIEWER,
                                   seconds=45, allow_lan=True) as (url, _, _):
            port = url.port
            config = {'url':str(url), 'host':str(host),
                      'ca':(root / 'server-tls' / 'ca.pem').read_text('ascii'),
                      'cert':(root / 'client-tls' / 'cert.pem').read_text('ascii'),
                      'key':(root / 'client-tls' / 'key.pem').read_text('ascii')}
            msg = await command(worker, encode(config | {'action':'unapproved'}), step='unapproved')
            assert msg == 'UNAPPROVED_DENIED'
            print(msg, flush=True)
            peer = identities.approve(public, control=False)
            msg = await command(worker, encode(config | {'action':'first'}), step='first')
            assert msg == 'FIRST_VIEW_OK CONTROL_DENIED REPLAY_DENIED'
            print(msg, flush=True)
            async with remote(worker) as proc:
                async def expect(marker):
                    line = await asyncio.wait_for(proc.stdout.readline(), 8)
                    if line.strip() != marker.encode('ascii'):
                        raise RuntimeError(f'147 did not report {marker}')
                    print(marker, flush=True)

                proc.stdin.write(encode(config | {'action':'reconnect'}))
                await proc.stdin.drain()
                await expect('RECONNECT_READY')
                DeviceGrants(grants_path).revoke(peer)
                await expect('REVOKED FRESH_PROOF_DENIED')
                if interactive:
                    proc.stdin.write(b'FINISH\n')
                else:
                    assert identities.approve(public, control=False) == peer
                    proc.stdin.write(b'REGRANTED\n')
                await proc.stdin.drain()
                proc.stdin.close()
                await expect('OPERATOR_TRIAL_REVOKED' if interactive else 'OLD_UNUSED_DENIED NEW_PROOF_OK')
                assert await asyncio.wait_for(proc.wait(), 5) == 0
        return True
    finally:
        validate_port = (f"s=socket.socket(); s.settimeout(2); assert s.connect_ex(('{HOST}',{port})) != 0; "
                         if port is not None else '')
        cleanup = await command(pyexec(GUARD + f"import pathlib,shutil; p=pathlib.Path('{dest}'); "
            "shutil.rmtree(p) if p.is_dir() else None; assert not p.exists(); " + validate_port + "print('CLEAN')"),
            step='147 direct pairing cleanup')
        assert cleanup == 'CLEAN'
        if port is not None:
            with socket.socket() as sock:
                sock.settimeout(1)
                assert sock.connect_ex((HOST, port)) != 0
            assert not (root / 'server-tls' / 'leaf-key.pem').exists()
            assert not (root / 'client-tls' / 'key.pem').exists()
            print('DIRECT_PAIRING_CLEAN BOTH_PORT_CHECKS_CLOSED', flush=True)


if __name__ == '__main__':
    flags = sys.argv[1:]
    if socket.gethostname().lower() != 'xj-f' or flags not in (['--authorized-147-direct-pairing'],
              ['--authorized-147-direct-pairing', '--operator-approval']) or not __debug__:
        raise SystemExit('requires xj-f and --authorized-147-direct-pairing')
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='rc-direct-pair-', dir=scratch) as work:
        interactive = '--operator-approval' in flags
        success = asyncio.run(asyncio.wait_for(run(Path(work), interactive=interactive), 210 if interactive else 80))
    if success:
        print('DIRECT_PAIRING_147_OPERATOR_PASS' if interactive else 'DIRECT_PAIRING_147_PASS', flush=True)
