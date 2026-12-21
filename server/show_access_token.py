"""Print the local server address and client access token (run locally as admin)."""
import json
import os
import sys
from pathlib import Path

cfg_path = Path(sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.environ.get('ProgramData', r'C:\ProgramData'), 'HermesRtcServer', 'server.json'))
cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
print('服务器地址: ' + str(cfg.get('public_url', '')))
print('访问令牌: ' + str(cfg.get('access_token', '')))
print('中继地址: ' + str(cfg.get('relay_public', '')))
print('网关指纹: ' + str(cfg.get('gateway_fp', '')))
