import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage_pair_trial as S

APP = 'C:/rtc-numeric/RemoteClientLanTrial'
saved = (S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS)
S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
S.DEST = 'Administrator@192.168.6.146'
S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
try:
    print('exists:', S.ps(f"Test-Path '{APP}/runtime/python.exe'; Test-Path '{APP}/listen_probe.py'", remote=True).replace('\r', '').replace('\n', ' '))
    print('run:', S.ps(f"& '{APP}/runtime/python.exe' -c 'print(123)' 2>&1", remote=True)[:400])
finally:
    S.PEER_NAME, S.PEER, S.DEST, S.SSH_OPTS = saved
