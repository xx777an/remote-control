"""Deploy the current trial bundle to every test machine and verify it landed."""
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import probe_lan_147 as P147  # noqa: E402

ARCHIVE = HERE / ('out/' + os.environ.get('RTC_DEPLOY_ARCHIVE', 'RemoteClientLanTrial-S9.1-nine-digit-firewall4-internal-qa.zip'))
EXE_MEMBER = 'RemoteClientLanTrial/RemoteClientLanTrial.exe'
ROOT = 'C:/rtc-numeric'
APP = ROOT + '/RemoteClientLanTrial'

with zipfile.ZipFile(ARCHIVE) as z:
    EXE_SHA = hashlib.sha256(z.read(EXE_MEMBER)).hexdigest()

HOSTS = [
    ('xj-f', False, '192.168.6.2', None, None),
    ('147', True, '192.168.6.3', 'Administrator@192.168.6.3', P147.SSH_OPTS),
    ('ai9h365-880m', True, '192.168.6.4', 'Administrator@192.168.6.4',
     [*P147.SSH_OPTS[:P147.SSH_OPTS.index('-i')], '-i', str(Path.home() / '.ssh/id_ed25519_remote'),
      '-o', 'HostKeyAlias=192.168.6.4']),
    ('126k-47lp', True, '192.168.6.146', 'Administrator@192.168.6.146',
     [*P147.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']),
]


def ps(dest, opts, script):
    import base64
    enc = base64.b64encode(("$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; " + script).encode('utf-16le')).decode()
    out = subprocess.run(['ssh', *opts, dest, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', enc],
                         capture_output=True, text=True, errors='replace', timeout=900)
    if out.returncode != 0:
        raise RuntimeError(out.stderr[-400:] or out.stdout[-400:])
    return out.stdout.strip()


def upload(dest, opts, files, directory):
    subprocess.run(['scp', '-q', *opts, *map(str, files), dest + ':' + directory + '/'], check=True, timeout=900)


ONLY = [s.strip() for s in os.environ.get('RTC_DEPLOY_ONLY', '').split(',') if s.strip()]

for name, remote, ip, dest, opts in HOSTS:
    if ONLY and name not in ONLY:
        print(f"{name} skipped (RTC_DEPLOY_ONLY)")
        continue
    try:
        if remote:
            ps(dest, opts, f"Get-Process RemoteClientLanTrial,rtc-lan-auth9 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; "
                           f"if (Test-Path '{ROOT}') {{ Remove-Item '{ROOT}' -Recurse -Force }}; New-Item -ItemType Directory -Path '{ROOT}' | Out-Null; 'staged'")
            upload(dest, opts, [ARCHIVE], ROOT)
            ps(dest, opts, f"Expand-Archive -LiteralPath '{ROOT}/{ARCHIVE.name}' -DestinationPath '{ROOT}' -Force; "
                           f"Remove-Item -LiteralPath '{ROOT}/{ARCHIVE.name}' -Force; 'expanded'")
            out = ps(dest, opts, f"$p=Start-Process -FilePath '{APP}/RemoteClientLanTrial.exe' -ArgumentList '--firewall-setup' -Wait -PassThru; "
                                 f"'exit=' + $p.ExitCode + ' ' + (Get-Content '{APP}/firewall.ok')")
        else:
            subprocess.run(['powershell', '-NoProfile', '-Command',
                            "Get-Process RemoteClientLanTrial,rtc-lan-auth9 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue"],
                           capture_output=True)
            if Path(ROOT).exists():
                shutil.rmtree(ROOT)
            with zipfile.ZipFile(ARCHIVE) as z:
                z.extractall(ROOT)
            out = subprocess.run(['powershell', '-NoProfile', '-Command',
                                  f"$p=Start-Process -FilePath '{APP.replace('/', chr(92))}\\RemoteClientLanTrial.exe' -ArgumentList '--firewall-setup' -Wait -PassThru; "
                                  f"'exit=' + $p.ExitCode + ' ' + (Get-Content '{APP.replace('/', chr(92))}\\firewall.ok')"],
                                 capture_output=True, text=True, timeout=300).stdout.strip()
        got = ps(dest, opts, f"(Get-FileHash '{APP}/RemoteClientLanTrial.exe').Hash.ToLower()") if remote else \
            hashlib.sha256((Path(APP) / 'RemoteClientLanTrial.exe').read_bytes()).hexdigest()
        print(name, out[-70:], 'exe_ok=', got == EXE_SHA, flush=True)
    except Exception as exc:
        print(name, 'FAILED', str(exc)[:300], flush=True)
