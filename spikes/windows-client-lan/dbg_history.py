import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

q = ("Get-ChildItem (Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial/connection-history/numeric-v1') -Recurse -File | "
     "ForEach-Object { $_.FullName; Get-Content -Raw $_.FullName }")
for side, label in ((False, 'xj-f'), (True, '126k-47lp')):
    print('=====', label)
    print(ps(q, remote=side)[:1200])
