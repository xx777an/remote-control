import hashlib
import subprocess as sp
from concurrent.futures import ThreadPoolExecutor
import deploy_s63_trial as d


def main():
    source = hashlib.sha256((d.old.TOOLS/'clipboard_text.py').read_bytes()).hexdigest().upper()
    assert hashlib.sha256((d.ROOT/'clipboard_text.py').read_bytes()).hexdigest().upper() == source
    assert (d.ROOT/'clipboard_text.py.pre-shell-fix.bak').is_file()
    def verify(p):
        a, b, launcher = d.ps(f"(Get-FileHash '{d.REMOTE}/clipboard_text.py').Hash; (Test-Path '{d.REMOTE}/clipboard_text.py.pre-shell-fix.bak'); [IO.File]::ReadAllText('C:/rtc/{p[3]}').Contains('{d.REMOTE}/clipboard_session.py')", p).splitlines()
        assert (a, b, launcher) == (source, 'True', 'True')
        cmd = f'{d.new_python(p)} {d.REMOTE}/clipboard_session.py probe {d.REMOTE}/session.json'
        out = sp.check_output(['ssh', *d.old.options(p), d.old.target(p), cmd], timeout=15)
        assert b'S61_PEER_READY' in out
        return p[1] + ' FIX_HASH_LAUNCHER_PIN_PASS'
    log = d.ROOT/'status.log'
    before = log.read_text().count('S61_PROBE_OK')
    with ThreadPoolExecutor() as pool:
        print(*pool.map(verify, d.old.PEERS), sep=chr(10))
    assert log.read_text().count('S61_PROBE_OK') == before + 2
    print(d.ps(f"(Get-ScheduledTask -TaskName '{d.TASK}').State; (Get-ScheduledTaskInfo -TaskName '{d.TASK}').LastRunTime.AddHours(8).ToString('o')"))

if __name__ == '__main__':
    main()
