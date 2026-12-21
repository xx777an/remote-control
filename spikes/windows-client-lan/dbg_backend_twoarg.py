"""Does the packaged backend accept the two-argument (config only) contract?"""
import json
import shutil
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
cmd = [str(app / 'runtime' / 'python.exe'), '-u', str(app / 'lan_backend.py'), str(app / 'device/config.json')]
p = subprocess.Popen(cmd, cwd=str(app), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
time.sleep(4)
print('alive:', p.poll() is None, flush=True)
if p.poll() is None:
    s = subprocess.run(['powershell', '-NoProfile', '-Command',
                        f"(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object {{$_.LocalPort -eq {info['port']}}} | Out-String)"],
                       capture_output=True, text=True)
    print('LISTEN:', s.stdout.strip()[:400], flush=True)
    try:
        p.stdin.write('QUIT\n'); p.stdin.flush()
    except OSError:
        pass
try:
    out, err = p.communicate(timeout=20)
except subprocess.TimeoutExpired:
    p.kill(); out, err = p.communicate()
print('RC', p.returncode, flush=True)
print('OUT', (out or '')[:1200], flush=True)
print('ERR', (err or '')[:2500], flush=True)
try:
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{Path(info['remote']).parent.as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=True)
finally:
    shutil.rmtree(app.parent, ignore_errors=True)
print('CLEANED', flush=True)
