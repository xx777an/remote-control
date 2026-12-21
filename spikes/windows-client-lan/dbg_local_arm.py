"""Arm the LOCAL staged app and inspect the real process tree and listener."""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER_NAME, ps, stage, upload

info = stage(two_way=True, unified=True)
print(json.dumps(info), flush=True)
sys.argv[1:] = [info['tag']]
from check_pair_windows import LOCAL, SCRIPT, run

app = Path(info['local'])
for f in (SCRIPT, SCRIPT.with_name('trial_input_target.ps1'), SCRIPT.with_name('trial_foreground.ps1'), SCRIPT.with_name('trial_quiet.vbs')):
    (LOCAL / f.name).write_bytes(f.read_bytes())
print('arm:', run(False, 'arm'), flush=True)
for delay in (2, 6, 10):
    time.sleep(delay)
    print(f'--- t+{delay} ---', flush=True)
    print('python:', subprocess.run(['tasklist', '/FI', 'IMAGENAME eq python.exe', '/FO', 'CSV'],
                                    capture_output=True, text=True, encoding='mbcs', errors='replace').stdout.count('python.exe'), flush=True)
    print('app:', subprocess.run(['tasklist', '/FI', 'IMAGENAME eq RemoteClientLanTrial.exe', '/FO', 'CSV'],
                                 capture_output=True, text=True, encoding='mbcs', errors='replace').stdout.count('RemoteClientLanTrial.exe'), flush=True)
    net = subprocess.run(['netstat', '-ano'], capture_output=True, text=True, encoding='mbcs', errors='replace').stdout
    print('listener:', [l.strip() for l in net.splitlines() if f":{info['port']} " in l and 'LISTENING' in l], flush=True)
    print('status:', run(False, 'status')[:300], flush=True)
    log = app / 'ui-viewer.log'
    print('viewerlog:', log.read_text(errors='replace')[:300] if log.exists() else '(none)', flush=True)
print('closing:', run(False, 'close'), flush=True)
try:
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{Path(info['remote']).parent.as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=True)
finally:
    shutil.rmtree(app.parent, ignore_errors=True)
print('CLEANED', flush=True)
