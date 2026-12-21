"""Read-only controller package preflight; does not start a session or use the clipboard."""
import json
from pathlib import Path
import subprocess
import sys

# Embeddable Windows Python may omit the script directory via ._pth.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def check_controller(config):
    import clipboard_session
    import rtc_drop_reverse
    settings = json.loads(config.read_text(encoding='utf-8-sig'))
    if settings.get('drop') is not True or settings.get('drop_shell') != 'resolve.exe':
        raise ValueError('expected bundled resolver and drop enabled')
    helper = config.resolve().with_name('resolve.exe')
    if not helper.is_file():
        raise ValueError('missing bundled resolver')
    for args in (('bad', '0'), ('--source', 'bad', '0')):
        result = subprocess.run([str(helper), *args], cwd=helper.parent,
                                capture_output=True, timeout=5)
        if result.returncode != 2 or result.stdout:
            raise ValueError('unexpected bundled resolver rejection')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: check_s72_bundle.py session.json')
    check_controller(Path(sys.argv[1]))
    print('S72_CONTROLLER_BUNDLE_PASS')