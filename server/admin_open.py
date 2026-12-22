"""Open the local-only server admin page in the default browser."""
import json
import os
import webbrowser
from pathlib import Path


def main():
    cfg_path = Path(os.environ.get('RTC_SERVER_CONFIG') or (
        Path(os.environ.get('ProgramData', r'C:\ProgramData')) / 'yuankong-server' / 'server.json'))
    port = 9096
    try:
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        port = int(cfg.get('admin_port') or 9096)
    except Exception:
        pass
    webbrowser.open('http://127.0.0.1:%d/' % port)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
