"""Reload only the daily xj-f project workers, when nobody is connected."""
import time
import urllib.request
from activate_daily_host import ROOT, get, powershell, processes, ready, start, stop


def main():
    assert get('warm-status') == {}, 'active video; no restart'
    assert not (ROOT / 'state/mouse_accel_backup.json').exists(), 'active game mode; no restart'
    assert powershell("@(Get-NetTCPConnection -State Established -LocalPort 8850,8851 -ErrorAction SilentlyContinue).Count").strip() == b'0', 'active input or cursor; no restart'
    rows = processes()
    supervisors = [r for r in rows if r['Name'] == 'pythonw.exe' and 'tools/daily_host.py' in (r['CommandLine'] or '').replace(chr(92), '/')]
    assert len(supervisors) == 1
    parent = supervisors[0]['ProcessId']
    workers = [r for r in rows if r['ParentProcessId'] == parent and r['Name'] == 'python.exe']
    assert len(workers) == 2 and all(any(f'tools/{name}.py' in (r['CommandLine'] or '') for r in workers) for name in ('native_stream', 'input_server'))
    assert get('warm-status') == {}, 'video connected during preflight; no restart'
    for worker in workers:
        stop(worker['ProcessId'])
    try:
        print('listeners', ready(True))
        print('tabs', urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:8860/display-tabs', timeout=2).read().decode())
        assert any(r['ProcessId'] == parent for r in processes()), 'supervisor went away'
    except Exception:
        stop(parent)
        p = start(legacy=True)
        print('rollback listeners', p.pid, ready(False), flush=True)
        raise


if __name__ == '__main__':
    main()
