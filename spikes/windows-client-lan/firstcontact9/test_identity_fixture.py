"""Opt-in Go interop fixture; only creates identities inside the Go test temp root."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lan_auto_identity import CERT, KEY, configure, operator, read_private


def main(root):
    rows = []
    for name in ('controlled', 'controller'):
        profile = root / name
        profile.mkdir()
        code, settings = configure(profile, '127.0.0.1', numeric=True)
        cert = settings.parent / CERT
        key = settings.parent / KEY
        read_private(key, operator())
        rows.append(dict(code=code, cert=str(cert), key=str(key)))
    # The test child sends paths to its parent, not credential contents.
    print(json.dumps(rows, ensure_ascii=True))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
