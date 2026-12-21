"""Run the staged backend directly and capture why it exits."""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER_NAME, ps, stage

info = stage(two_way=True, unified=True)
print(json.dumps(info), flush=True)
app = Path(info['local'])
code = (app / 'device' / 'code.txt').read_text().strip()
cmd = [str(app / 'runtime' / 'python.exe'), '-u', str(app / 'lan_backend.py'),
       str(app / 'device' / 'config.json'), code, str(app / 'viewer' / 'ffdec_client.exe')]
print('CMD', cmd, flush=True)
p = subprocess.Popen(cmd, cwd=str(app), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
try:
    time.sleep(4)
    print('alive after 4s:', p.poll() is None, flush=True)
    if p.poll() is None:
        try:
            p.stdin.write('QUIT\n'); p.stdin.flush()
        except OSError:
            pass
    out, err = p.communicate(timeout=15)
    print('RC', p.returncode, flush=True)
    print('STDOUT', (out or '')[:1500], flush=True)
    print('STDERR', (err or '')[:3000], flush=True)
finally:
    if p.poll() is None:
        p.kill()
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{Path(info['remote']).parent.as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=True)
    import shutil
    shutil.rmtree(Path(info['local']).parent, ignore_errors=True)
    print('CLEANED', flush=True)
