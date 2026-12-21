"""Stage the same portable release on xj-f and 147, with a short-lived LAN pair."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import zipfile

from probe_lan_147 import DEST, HOST, PEER, SSH_OPTS
from test_lan_backend import Lan

HERE = Path(__file__).resolve().parent
ZIP = HERE / 'out/RemoteClientLanTrial-internal.zip'
BASE = Path(os.environ['LOCALAPPDATA']) / 'HermesRtcTrial'
REMOTE = 'C:/Users/Administrator/AppData/Local/HermesRtcTrial'
PEER_NAME = '147'
ISOLATED_AUDIO_PEERS = frozenset(('126k-47lp', 'ai9h365-880m'))

if os.environ.get('RTC_TRIAL_PEER_NAME'):
    PEER_NAME = os.environ['RTC_TRIAL_PEER_NAME'].lower()
    if PEER_NAME not in ISOLATED_AUDIO_PEERS:
        raise ValueError('unknown trial peer')
    PEER = str(ipaddress.IPv4Address(os.environ['RTC_TRIAL_PEER_IP']))
    if not ipaddress.IPv4Address(PEER) in ipaddress.IPv4Network('192.168.6.0/24') or PEER in (HOST, '192.168.6.3'):
        raise ValueError('the verified replacement peer must be on the test LAN and must not be 147')
    DEST = 'Administrator@' + PEER
    # Keep each host's existing enrollment and identity, not 147's login key for AI9.
    if PEER_NAME == 'ai9h365-880m':
        SSH_OPTS = [*SSH_OPTS[:SSH_OPTS.index('-i')], '-i', str(Path.home() / '.ssh/id_ed25519_remote'),
                    '-o', 'HostKeyAlias=192.168.6.4']
    else:
        SSH_OPTS = [*SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']


def ps(script, remote=False):
    cmd = ['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
           base64.b64encode(("$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; " + script).encode('utf-16le')).decode()]
    if remote:
        cmd = ['ssh', *SSH_OPTS, DEST, *cmd]
    return subprocess.check_output(cmd, timeout=35).decode(errors='replace').strip()


def stage(two_way=False, *, unified=False, forward_drop=False, on_prepared=None):
    if forward_drop and (PEER_NAME != 'ai9h365-880m' or not two_way or not unified or not callable(on_prepared)):
        raise ValueError('forward-drop staging requires the scoped AI9 harness and cleanup receipt')
    if PEER_NAME == 'ai9h365-880m' and not forward_drop:
        raise ValueError('AI9 is authorized here only for the isolated audio harness or the explicit forward-drop harness')
    if unified and not two_way:
        raise ValueError('the unified candidate is only tested as a role-swapping pair')
    archive = (HERE / ('out/RemoteClientLanTrial-two-way-audio-drop.zip' if unified else
                       'out/RemoteClientLanTrial-two-way.zip')) if two_way else ZIP
    if unified and os.environ.get('RTC_TRIAL_ARCHIVE'):
        archive = Path(os.environ['RTC_TRIAL_ARCHIVE']).resolve(strict=True)
        if archive.parent != HERE / 'out' or not archive.name.startswith('RemoteClientLanTrial-') or archive.suffix != '.zip':
            raise ValueError('not an isolated candidate archive')
    tag = 'lan-' + secrets.token_hex(4)
    local = BASE / tag
    remote = REMOTE + '/' + tag
    assert not local.exists()
    archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
    fixture_codes = ('310000002', '310000001')
    local_code, remote_code = (str(secrets.randbelow(900000000) + 100000000) for _ in range(2))
    assert local_code != remote_code
    with socket.socket() as s:
        s.bind((HOST, 0))
        port = s.getsockname()[1]
    if PEER_NAME != '147' and ps('$env:COMPUTERNAME', remote=True).lower() != PEER_NAME:
        raise RuntimeError('trial peer identity does not match the requested machine')
    remote_bind = '127.0.0.1' if forward_drop else PEER
    remote_port = int(ps(f"$s=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse('{remote_bind}'),0); "
                         "try{$s.Start();$s.LocalEndpoint.Port}finally{$s.Stop()}", remote=True)) if two_way else 0
    local_app = local / 'RemoteClientLanTrial'
    remote_app = remote + '/RemoteClientLanTrial'
    result = dict(tag=tag, local=str(local_app), remote=remote_app, local_code=local_code,
                  remote_code=remote_code, port=port, remote_port=remote_port, peer_name=PEER_NAME)
    if forward_drop:
        if ps(f"Test-Path -LiteralPath '{remote}'", remote=True) != 'False':
            raise RuntimeError('scoped drop staging directory already exists')
        result['purpose'] = 'forward-drop'
        on_prepared(result.copy())
        print(json.dumps(result), flush=True)
    elif on_prepared is not None:
        if PEER_NAME != '126k-47lp' or not unified or not callable(on_prepared) or (
                ps(f"Test-Path -LiteralPath '{remote}'", remote=True) != 'False'):
            raise RuntimeError('early cleanup receipt requires a fresh, scoped replacement pair')
        on_prepared(result.copy())
    try:
        Lan.setUpClass()
        case = Lan()
        case.channels = None
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            remote_identity = Path(tmp)
            for on_remote, code, peer_code, identity, other in (
                (False, local_code, remote_code, fixture_codes[0], fixture_codes[1]),
                (True, remote_code, local_code, fixture_codes[1], fixture_codes[0]),
            ):
                cfg = case.config(identity, remote_port if on_remote else port, other, port if on_remote else remote_port or port)
                cfg['device_code'] = code
                cfg['listen']['address'] = (remote_bind if two_way else '127.0.0.1') if on_remote else HOST
                if two_way:
                    cfg['clipboard'] = False  # the bidirectional input check never touches user clipboard
                    cfg['audio'] = False  # do not stream the user's playback during input acceptance
                    cfg['drop'] = forward_drop
                cfg['peers'][peer_code] = cfg['peers'].pop(other)
                cfg['peers'][peer_code]['address'] = PEER if not on_remote else HOST
                if not on_remote:
                    local.mkdir(parents=True)
                    with zipfile.ZipFile(archive) as z:
                        z.extractall(local)
                    target = local / 'RemoteClientLanTrial/device'
                    target.mkdir()
                    ps(acl(str(target)))
                else:
                    target = remote_identity
                for file in cfg['tls'].values():
                    shutil.copy2(case.root / file, target / file)
                (target / 'config.json').write_text(json.dumps(cfg), encoding='ascii')
                (target / 'code.txt').write_text(code, encoding='ascii')
            ps(f"New-Item -ItemType Directory -Path '{remote}' | Out-Null", remote=True)
            upload([archive], remote)
            remote_zip = remote + '/' + archive.name
            ps(f"if ((Get-FileHash -Algorithm SHA256 -LiteralPath '{remote_zip}').Hash -ne '{archive_hash}') {{throw 'hash mismatch'}}; "
               f"Expand-Archive -LiteralPath '{remote_zip}' -DestinationPath '{remote}'; Remove-Item -LiteralPath '{remote_zip}'", remote=True)
            remote_device = remote + '/RemoteClientLanTrial/device'
            ps(f"New-Item -ItemType Directory -Path '{remote_device}' | Out-Null; " + acl(remote_device), remote=True)
            upload(sorted(remote_identity.iterdir()), remote_device)

        if two_way:
            files = ('RemoteClientLanTrial.exe', 'viewer/vplenc-combined.exe', 'viewer/ffdec_client.exe', 'lan_backend.py')
            if unified:
                files += ('features/rtc_audio.py', 'features/rtc_drop_session.py', 'features/resolve.exe')
            for file in files:
                digest = hashlib.sha256((local_app / file).read_bytes()).hexdigest()
                observed = ps(f"(Get-FileHash -Algorithm SHA256 -LiteralPath '{remote_app}/{file}').Hash", remote=True)
                assert observed.lower() == digest, file
            print('TWO_WAY_PACKAGE_HASHES_MATCH', flush=True)
        assert ps(f"(Get-Content -LiteralPath '{remote_device}/code.txt').Trim()", remote=True) == remote_code
        assert (local_app / 'device/code.txt').read_text() == local_code
        if not forward_drop:
            print(json.dumps(result), flush=True)
        return result
    finally:
        Lan.doClassCleanups()


def acl(path):
    return (f"$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value; "
            f"& icacls.exe '{path}' /inheritance:r /grant:r ('*'+$sid+':(OI)(CI)F') '*S-1-5-18:(OI)(CI)F' | Out-Null; "
            "if ($LASTEXITCODE -ne 0) {throw 'ACL setup failed'}")


def upload(files, directory):
    subprocess.run(['scp', '-q', *SSH_OPTS, *map(str, files), DEST + ':' + directory + '/'], check=True, timeout=45)


if __name__ == '__main__':
    stage()
