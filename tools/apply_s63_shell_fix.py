"""Roll out the verified Shell CF_HDROP fix without changing the RTC viewer."""
import hashlib
import shutil
import subprocess as sp
import sys
import time

import deploy_s63_trial as d

SOURCE = d.old.TOOLS / 'clipboard_text.py'
NAME = 'clipboard_text.py'
CANDIDATE = NAME + '.shell-stage'
BACKUP = NAME + '.pre-shell-fix.bak'


def idle():
    lines = (d.ROOT / 'status.log').read_text().splitlines()
    assert lines.count('S61_SYNC_OPEN') == lines.count('S61_SYNC_CLOSED'), 'clipboard is in use'
    return len(lines)


def replace(root, peer, rollback=False):
    installed, candidate, backup = (f'{root}/{name}' for name in (NAME, CANDIDATE, BACKUP))
    expected = hashlib.sha256(SOURCE.read_bytes()).hexdigest().upper()
    if rollback:
        return d.ps(f"if ((Test-Path '{backup}') -and ((Get-FileHash '{installed}').Hash -eq '{expected}')) {{ [IO.File]::Replace('{backup}','{installed}','{candidate}.rejected') }}", peer)
    return d.ps(f"""if ((Get-FileHash '{candidate}').Hash -ne '{expected}' -or (Test-Path '{backup}')) {{throw 'invalid staged version'}}
    [IO.File]::Replace('{candidate}','{installed}','{backup}')
    if ((Get-FileHash '{installed}').Hash -ne '{expected}' -or -not (Test-Path '{backup}')) {{throw 'readback mismatch'}}
    (Get-FileHash '{installed}').Hash""", peer)


def restart(at):
    d.ps(f"Stop-ScheduledTask -TaskName '{d.TASK}'")
    for delay in (2, 5, 15):
        time.sleep(delay)
        d.ps(f"Start-ScheduledTask -TaskName '{d.TASK}'")
        for _ in range(20):
            if 'S61_LISTENING' in (d.ROOT/'status.log').read_text().splitlines()[at:]:
                return
            time.sleep(.2)
    raise RuntimeError('listener failed to restart')


def main():
    idle()
    peers = d.old.PEERS
    host_root = d.ROOT.as_posix()
    for p in peers:
        assert d.ps('$env:COMPUTERNAME', p).lower() == p[1].lower()
        assert d.ps(f"[IO.File]::ReadAllText('C:/rtc/{p[3]}').Contains('{d.REMOTE}/clipboard_session.py')", p) == 'True'
        sp.run(['scp', *d.old.options(p), str(SOURCE), d.old.target(p)+':'+d.REMOTE+'/'+CANDIDATE], check=True, timeout=20)
    shutil.copyfile(SOURCE, d.ROOT/CANDIDATE)
    at = idle()
    changed = []
    restarted = False
    try:
        for root, peer in [(d.REMOTE, p) for p in peers] + [(host_root, None)]:
            changed.append((root, peer))
            print(peer[1] if peer else 'xj-f', 'SHELL_FIX_SHA256', replace(root, peer), flush=True)
        at = idle()
        restarted = True
        restart(at)
        for p in peers:
            cmd = f'{d.new_python(p)} {d.REMOTE}/clipboard_session.py probe {d.REMOTE}/session.json'
            out = sp.check_output(['ssh', *d.old.options(p), d.old.target(p), cmd], timeout=15)
            assert b'S61_PEER_READY' in out
            print(p[1], 'V3_PINNED_READY', flush=True)
        assert (d.ROOT/'status.log').read_text().splitlines()[at:].count('S61_PROBE_OK') == 2
        print(d.ps(f"$t=Get-ScheduledTask -TaskName '{d.TASK}'; $t.State; (Get-ScheduledTaskInfo -TaskName '{d.TASK}').LastRunTime.AddHours(8).ToString('o')"))
    except BaseException:
        for root, peer in reversed(changed):
            replace(root, peer, rollback=True)
        if restarted:
            restart(idle())
        raise


if __name__ == '__main__':
    if sys.argv[1:] == ['--wake']:
        NAME = 'clipboard_file_session.py'
        SOURCE = d.old.TOOLS / NAME
        CANDIDATE = NAME + '.wake-stage'
        BACKUP = NAME + '.pre-wake.bak'
    elif sys.argv[1:]:
        raise SystemExit('usage: apply_s63_shell_fix.py [--wake]')
    main()
