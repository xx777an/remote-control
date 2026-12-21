"""Switch the daily encoder atomically while idle; leave supervisor and listeners running."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
from activate_daily_host import ROOT, get, powershell


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(rollback):
    version = int(os.getenv('RTC_DEPLOY_VERSION', '24'))
    root = ROOT / 'spikes/005-video/cpp/vplenc/bin'
    live = root / 'vplenc-warm.exe'
    new = root / f'vplenc-cursor-v{version}.exe'
    backup = root / f'vplenc-warm-before-cursor-v{version}.exe'
    assert get('warm-status') == {}, 'active video; encoder left untouched'
    assert b'vplenc-warm.exe --host 0.0.0.0 --port 8860' in powershell("(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*tools/native_stream.py*--warm-daily*' -and $_.Name -eq 'python.exe' }).CommandLine")
    if not rollback and not backup.exists():
        shutil.copy2(live, backup)
        assert digest(live) == digest(backup)
    source = backup if rollback else new
    temp = live.with_suffix('.swap.exe')
    shutil.copy2(source, temp)
    try:
        assert get('warm-status') == {}, 'video connected during deployment'
        os.replace(temp, live)
    finally:
        temp.unlink(missing_ok=True)
    sha = digest(live)
    assert sha == digest(source)
    print(f'{live.name} SHA256={sha}, rollback={backup.name}')


if __name__ == '__main__':
    main('--rollback' in sys.argv)
