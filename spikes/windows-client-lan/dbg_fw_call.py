import base64
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_pair_trial import DEST, SSH_OPTS

script = ("& 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/fwprobe/qa_firewall.ps1' "
          "-AppDir 'C:/Users/Administrator/AppData/Local/HermesRtcTrial/probe/RemoteClientLanTrial' -Rule 'Hermes-Probe-FW'")
enc = base64.b64encode(("$ErrorActionPreference='Continue'; $ProgressPreference='SilentlyContinue'; " + script).encode('utf-16le')).decode()
cmd = ['ssh', *SSH_OPTS, DEST, 'powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', enc]
p = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
print('RC', p.returncode)
print('OUT', p.stdout[-800:])
print('ERR', p.stderr[-1500:])
