"""Stage, then load the packaged backend config with the real TLS files to see the ValueError."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from stage_pair_trial import PEER_NAME, ps, stage

info = stage(two_way=True, unified=True)
print(json.dumps(info), flush=True)
app = Path(info['local'])
probe = Path.home() / 'AppData/Local/hermes/cache/scratch/probe_cfg.py'
proc = subprocess.run([str(app / 'runtime' / 'python.exe'), str(probe), str(app)], cwd=str(app),
                      capture_output=True, text=True, encoding='utf-8', errors='replace')
print('RC', proc.returncode, flush=True)
print('OUT', proc.stdout[-2500:], flush=True)
print('ERR', proc.stderr[-4000:], flush=True)
try:
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{Path(info['remote']).parent.as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=True)
finally:
    shutil.rmtree(app.parent, ignore_errors=True)
print('CLEANED', flush=True)
