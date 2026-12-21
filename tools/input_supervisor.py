"""Run input_server.py with SYSTEM privilege in the active desktop session.

Windows UIPI blocks a normal (medium/high) input process from clicking higher-integrity
windows such as the csrss system-error dialogs and UAC prompts. RtcSystemHost (installed
as a SYSTEM startup task) duplicates its SYSTEM token into the console session and starts
input_server.py there. This supervisor is the normal process the engine owns: it asks the
host to launch, then waits for its exit marker. If the host is unavailable it falls back to
a normal in-session launch so remote control still works.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

QUEUE = Path(r'C:\ProgramData\HermesRtc\syshost')


BOOT = ('import os,runpy,sys; '
        'sys.argv=sys.argv[1:]; sys.path.insert(0,os.path.dirname(sys.argv[0])); '
        'runpy.run_path(sys.argv[0],run_name="__main__")')


def python_argv(script, args):
    # The bundled embeddable Python does not add the script directory to sys.path
    # (and uses python3xx._pth), so boot the same way ManagedEngine does.
    return ['-u', '-B', '-c', BOOT, str(script)] + list(args)


def run_local(script, args):
    p = subprocess.Popen([sys.executable] + python_argv(script, args))
    return p.wait()


def main():
    script = Path(__file__).resolve().with_name('input_server.py')
    args = sys.argv[1:]
    cwd = str(Path.cwd())
    log = str(Path(cwd) / 'input_server.py.log')
    if QUEUE.is_dir():
        rid = uuid.uuid4().hex
        req_path = QUEUE / ('req-%s.json' % rid)
        tmp = QUEUE / ('req-%s.tmp' % rid)
        req = {'exe': sys.executable, 'args': python_argv(script, args),
               'cwd': cwd, 'log': log, 'owner': os.getpid()}
        placed = False
        try:
            tmp.write_text(json.dumps(req), encoding='utf8')
            os.replace(tmp, req_path)
            placed = True
        except OSError:
            pass
        if placed:
            res_path = QUEUE / ('res-%s.json' % rid)
            deadline = time.monotonic() + 6.0
            res = None
            while time.monotonic() < deadline:
                if res_path.exists():
                    try:
                        res = json.loads(res_path.read_text('utf-8-sig'))
                    except Exception:
                        res = None
                    break
                time.sleep(0.03)
            if res is not None:
                try:
                    res_path.unlink(missing_ok=True)
                except OSError:
                    pass
                if res.get('ok'):
                    done_path = QUEUE / ('done-%s.json' % rid)
                    while not done_path.exists():
                        # If stopped while the child is still exiting, keep waiting: the host
                        # kills the child if this supervisor disappears.
                        time.sleep(0.05)
                    code = 0
                    try:
                        code = int(json.loads(done_path.read_text('utf-8-sig')).get('exit', 0))
                    except Exception:
                        pass
                    try:
                        done_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    sys.exit(code)
            else:
                try:
                    req_path.unlink(missing_ok=True)
                except OSError:
                    pass
    sys.exit(run_local(script, args))


if __name__ == '__main__':
    main()
