"""Bounded xj-f -> 147 video preflight; no persistent install or input injection."""
import asyncio
import hashlib
import json

from pathlib import Path
import secrets
import subprocess
from uuid import uuid4

import probe_engine as engine
from probe_tls_engine import cleanup
from test_lan_backend import Lan

HOST = '192.168.6.2'
PEER = '192.168.6.3'
DEST = 'Administrator@' + PEER
SSH_OPTS = ['-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
            '-o', 'IdentitiesOnly=yes', '-i', str(Path.home() / '.ssh/id_ed25519_147')]
HERE = Path(__file__).resolve().parent
VIEWER = HERE / 'out/viewer/ffdec_client.exe'


def ssh(command, **kwargs):
    return subprocess.run(['ssh', *SSH_OPTS, DEST, command], check=True, timeout=22, **kwargs)


async def verify(http, keys, cursor):
    Lan.setUpClass()
    case = Lan()
    case.channels = dict(http=http, input=keys, cursor=cursor)
    remote = 'C:/Users/Administrator/AppData/Local/Temp/rtc-s91-' + uuid4().hex
    created = False
    try:
        host_code, peer_code = '310000002', '310000001'
        port = engine.reserve()
        rcfg = case.config(peer_code, 0, host_code, port)
        rcfg['peers'][host_code]['address'] = HOST
        cfg = case.config(host_code, port, peer_code, port)
        cfg['listen']['address'] = HOST
        cfg['peers'][peer_code]['address'] = PEER
        staging = case.root / 'config.json'
        staging.write_text(json.dumps(rcfg), encoding='ascii')
        ssh('mkdir ' + remote.replace('/', chr(92)))
        created = True
        # Stage only the remote fixture's identity, not the host or signing keys.
        files = [HERE / 'probe_lan_controller.py', HERE / 'lan_backend.py', VIEWER, staging]
        files += [case.root / rcfg['tls'][key] for key in ('ca', 'cert', 'key')]
        subprocess.run(['scp', '-q', *SSH_OPTS, *map(str, files), DEST + ':' + remote + '/'],
                       check=True, timeout=22)
        rd = remote.replace('/', chr(92))
        ssh(f'copy /y C:\\rtc\\*.dll {rd} >nul')
        sha = hashlib.sha256(VIEWER.read_bytes()).hexdigest()
        observed = ssh(f'certutil -hashfile {rd}\\ffdec_client.exe SHA256', capture_output=True)
        assert sha.encode() in observed.stdout.lower(), 'remote viewer hash mismatch'
        host = await case.launch(cfg)
        password = str(secrets.randbelow(1000000)).zfill(6)
        await case.send(host, 'PASSWORD ' + password)
        await case.send(host, 'ACCEPT')
        await case.expect(host, 'ERROR NO_REQUEST')
        for mode, credential in (('approval', '-'), ('password', password)):
            proc = await asyncio.create_subprocess_exec('ssh', *SSH_OPTS, DEST,
                        f'py -3 -B {rd}\\probe_lan_controller.py {rd}\\config.json {rd}\\ffdec_client.exe',
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            capture = asyncio.create_task(proc.communicate(credential.encode('ascii') + bytes([10])))
            try:
                if mode == 'approval':
                    await case.expect(host, 'REQUEST ' + peer_code)
                    await case.send(host, 'ACCEPT')
                await case.expect(host, 'HOST')
                raw, _ = await asyncio.wait_for(asyncio.shield(capture), 24)
                text = raw.decode(errors='replace').strip()
                if proc.returncode or 'LAN_D3D11 decoded=' not in text:
                    raise RuntimeError(text)
                await case.expect(host, 'CLOSED')
                print(f'XJ-F_TO_147 mode={mode} {text}', flush=True)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    raw, _ = await capture
                    if raw:
                        print(raw.decode(errors='replace'), flush=True)
    finally:
        try:
            await cleanup(case)
        finally:
            Lan.doClassCleanups()
            if created:
                rd = remote.replace('/', chr(92))
                ssh(f'rmdir /s /q {rd} & if exist {rd} (exit /b 1) else (exit /b 0)')
                print('REMOTE_FIXTURE_REMOVED', flush=True)


if __name__ == '__main__':
    engine.main(after=lambda *ports: asyncio.run(verify(*ports)))
