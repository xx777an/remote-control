import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import ps

script = (
    "$d=Join-Path $env:LOCALAPPDATA 'RemoteClientLanTrial-identity-v2'; "
    "$j=Get-ChildItem $d -Filter 'listen9-*.json' | Select-Object -First 1; "
    "if (-not $j) {throw 'no identity'}; "
    "$code=(Get-Content -Raw $j.FullName | ConvertFrom-Json).device_code; "
    "Set-Content -LiteralPath (Join-Path $d 'locator9.txt') -Value $code -NoNewline -Encoding ASCII; "
    "'locator9=' + (Get-Content -Raw (Join-Path $d 'locator9.txt')) + ' code=' + $code"
)
for side, label in ((False, 'xj-f'), (True, '126k-47lp')):
    print(label, ps(script, remote=side)[:200])
