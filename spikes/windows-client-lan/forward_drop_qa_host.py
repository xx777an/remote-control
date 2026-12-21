"""Receiver-only safety gate for one disposable forward-drop trial.

As staged lan_backend.py, loads the unchanged lan_backend_unguarded.py sibling.
Never use it in an installed app. No windows or input are created by this shim.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys

TARGET = 'qa-forward-drop-target'
PAYLOAD_SIZE = 251 * 3001


def fixture_name(tag):
    if not re.fullmatch('lan-[0-9a-f]{8}', tag):
        raise ValueError('not a trial tag')
    return f'qa-forward-drop-{tag}.bin'


@contextmanager
def receiver_guard(drop, target, name, log):
    real_resolve, real_stage = drop.resolve_on_host, drop.drop.StagedDrop
    real_pin = drop.drop.pin_directory
    expected = ((name, PAYLOAD_SIZE),)

    async def resolve(helper, point):
        actual = await real_resolve(helper, point)
        # Do not redirect an unrelated/preselected Shell destination. Exact case
        # also avoids pathlib's case-folding on case-sensitive NTFS directories.
        if actual is None or os.fspath(actual) != os.fspath(target):
            log('DENY_RESOLVER')
            return None
        log('MATCH_RESOLVER')
        return actual

    def stage(directory, entries):
        # The production receiver calls this before issuing any READ frame.
        if os.fspath(directory) != os.fspath(target) or entries != expected:
            log('DENY_BATCH')
            raise ValueError('outside the forward-drop fixture allowlist')
        return real_stage(directory, entries)

    @contextmanager
    def guard_pin(directory, *, with_handle=False, allow_root=False):
        if os.fspath(directory) != os.fspath(target) or not with_handle:
            raise ValueError('unexpected forward-drop directory open')
        # Check the volume path for the very handle the real batch will use,
        # not a second DOS-path lookup after checking the mapping.
        with real_pin(directory, with_handle=True, allow_root=False) as bound:
            if bound[0] != pinned:
                log('DENY_DIRECTORY_MAPPING')
                raise ValueError('trial destination mapping changed')
            yield bound

    with real_pin(target) as pinned:
        if any(target.iterdir()):
            raise ValueError('trial destination must be empty at startup')
        drop.resolve_on_host = resolve
        drop.drop.StagedDrop = stage
        drop.drop.pin_directory = guard_pin
        try:
            log('ARMED')
            yield
        finally:
            drop.resolve_on_host = real_resolve
            drop.drop.StagedDrop = real_stage
            drop.drop.pin_directory = real_pin


def main():
    root = Path(__file__).absolute().parent
    base = Path(os.environ['LOCALAPPDATA']).resolve(strict=True) / 'HermesRtcTrial'
    tag = root.parent.name
    name = fixture_name(tag)
    config = root / 'device/config.json'
    if (sys.platform != 'win32' or Path(__file__).name != 'lan_backend.py'
            or root != base / tag / 'RemoteClientLanTrial'
            or root.resolve(strict=True) != root
            or len(sys.argv) != 2 or Path(sys.argv[1]).absolute() != config
            or config.resolve(strict=True) != config):
        raise ValueError('refusing a non-trial backend path')
    sys.path[:0] = [str(root), str(root / 'features'), str(root / 'engine/tools')]
    import lan_backend_unguarded as backend
    import rtc_drop_session as drop
    if (Path(backend.__file__) != root / 'lan_backend_unguarded.py'
            or Path(drop.__file__) != root / 'features/rtc_drop_session.py'):
        raise ValueError('unexpected trial backend modules')
    with config.open('rb') as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ValueError('oversized trial config')
    obj = json.loads(raw, object_pairs_hook=backend.unique)
    if (obj['drop'] is not True or obj['audio'] is not False
            or obj['clipboard'] is not False or obj['channels'] is not None
            or len(obj['peers']) != 1):
        raise ValueError('need a single explicit managed trial peer, forward-drop only')

    # Match install/launch only after the unique per-run evidence file is created.
    # Keep stdout available exclusively for the WinForms backend contract.
    trial_target = root / 'qa-forward-drop-shell' / TARGET
    if not trial_target.is_dir():
        raise ValueError('missing scoped drop destination')
    attach = backend.Backend.attach
    async def drop_without_remote_input(self, rd, wr, pin, token, index):
        if index != backend.CHANNELS.index('input'):
            return await attach(self, rd, wr, pin, token, index)

    backend.Backend.attach = drop_without_remote_input
    with (root / 'qa-forward-drop.guard.log').open('x', encoding='ascii', buffering=1) as f:
        def log(event):
            print(event, file=f, flush=True)

        with receiver_guard(drop, trial_target, name, log):
            return backend.main()


if __name__ == '__main__':
    sys.exit(main())
