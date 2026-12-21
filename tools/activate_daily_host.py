"""One-time migration of the identified legacy xj-f daily host processes."""
import json
from pathlib import Path
import socket
import subprocess as sp
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'tmp/run'


def powershell(script):
    return sp.check_output(['powershell.exe', '-NoProfile', '-Command', script], timeout=12)


def processes():
    raw = powershell("Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'bash.exe','python.exe','pythonw.exe' } | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress")
    return json.loads(raw.decode('utf-8', errors='replace'))


def get(path):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open('http://127.0.0.1:8860/' + path, timeout=.6) as response:
        return json.load(response)


def start(legacy=False):
    base = Path(sys._base_executable).with_name('pythonw.exe')
    assert base.is_file()
    logfile = RUN / 'daily-supervisor.log'
    args = [str(base), str(ROOT / 'tools/daily_host.py')]
    if legacy:
        args.append('--legacy')
    with logfile.open('ab') as f:
        p = sp.Popen(args, cwd=ROOT, stdin=sp.DEVNULL, stdout=f, stderr=f)
    return p


def ready(warm):
    for _ in range(30):
        try:
            out = get('outputs')
            if warm:
                get('warm-status')
            for port in (8850, 8851):
                with socket.create_connection(('127.0.0.1', port), .4):
                    pass
            return out
        except OSError:
            time.sleep(.3)
    raise RuntimeError('daily listeners missing')


def stop(pid):
    result = sp.run(['taskkill.exe', '/PID', str(pid), '/T', '/F'], capture_output=True, timeout=8)
    print('stop', pid, result.returncode, flush=True)


def main():
    assert get('outputs')['current'] == 0
    assert not (ROOT / 'state/mouse_accel_backup.json').exists()
    active = powershell("@(Get-NetTCPConnection -State Established -LocalPort 8850,8851 -ErrorAction SilentlyContinue).Count")
    assert active.strip() == b'0', active
    procs = processes()
    videos = [p for p in procs if p['Name'] == 'bash.exe' and 'bash.exe tools/host_supervisor.sh' in (p['CommandLine'] or '')]
    roots = [p for p in videos if p['ParentProcessId'] not in {v['ProcessId'] for v in videos}]
    inputs = [p for p in procs if p['Name'] == 'python.exe' and 'tools/input_server.py --port 8850 --output-file tmp/run/output.txt' in (p['CommandLine'] or '')]
    iroots = [p for p in inputs if p['ParentProcessId'] not in {v['ProcessId'] for v in inputs}]
    assert len(roots) == len(iroots) == 1, (roots, iroots)
    assert (ROOT / 'spikes/005-video/cpp/vplenc/bin/vplenc-warm.exe').is_file()
    for p in roots + iroots:
        stop(p['ProcessId'])
    p = start()
    try:
        print('DAILY_WARM_READY', p.pid, ready(True))
    except Exception:
        stop(p.pid)
        fallback = start(legacy=True)
        print('DAILY_ROLLBACK_READY', fallback.pid, ready(False))
        raise


if __name__ == '__main__':
    main()
