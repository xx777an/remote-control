"""Capture a staged config and ask the packaged backend why it is rejected."""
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
cfg = app / 'device' / 'config.json'
keep = Path.home() / 'AppData/Local/hermes/cache/scratch/staged-config.json'
keep.write_text(cfg.read_text(encoding='utf-8'), encoding='utf-8')
print('config keys:', sorted(json.loads(cfg.read_text(encoding='utf-8')).keys()), flush=True)
probe = (
    "import sys, json, traceback; sys.path.insert(0, r'%s');"
    "import lan_backend as b;"
    "from pathlib import Path;"
    "import os; os.chdir(r'%s');"
    "try:\n c=b.load_config(Path(r'%s'))\n print('LOADED', c.listen)\nexcept Exception as e:\n traceback.print_exc()"
) % (str(app), str(app), str(cfg))
proc = subprocess.run([str(app / 'runtime' / 'python.exe'), '-c', probe], cwd=str(app),
                      capture_output=True, text=True, encoding='utf-8', errors='replace')
print('RC', proc.returncode, flush=True)
print('OUT', proc.stdout[-3000:], flush=True)
print('ERR', proc.stderr[-3000:], flush=True)
try:
    ps(f"$ProgressPreference='SilentlyContinue'; Remove-Item -LiteralPath '{Path(info['remote']).parent.as_posix()}' -Recurse -Force -ErrorAction SilentlyContinue", remote=True)
finally:
    shutil.rmtree(app.parent, ignore_errors=True)
print('CLEANED', flush=True)
