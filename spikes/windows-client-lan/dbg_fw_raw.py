import base64
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import DEST, SSH_OPTS

def raw(script):
    enc = base64.b64encode(("$ErrorActionPreference='Continue'; " + script).encode('utf-16le')).decode()
    cmd = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', enc]
    p = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    return p.returncode, p.stdout.strip(), p.stderr.strip()

for label, script in (
    ('whoami', '(whoami)'),
    ('rules', "(Get-NetFirewallRule -Name 'Hermes-Probe-5987' -ErrorAction SilentlyContinue | Measure-Object).Count"),
    ('new', "New-NetFirewallRule -Name 'Hermes-Probe-5987' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5987 -Profile Any | Out-Null; 'CREATED'"),
):
    print(label, raw(script))
