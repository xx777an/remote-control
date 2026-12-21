"""Update only the idle, explicitly selected LAN trial viewer, with rollback."""
import hashlib
from pathlib import Path
import shutil
import sys

import check_pair_windows as pair

source = Path(__file__).parent / 'out/viewer-latency/ffdec_client.exe'
sha = hashlib.sha256(source.read_bytes()).hexdigest()
for remote in (False, True):
    root = pair.PEER if remote else str(pair.LOCAL)
    dest = Path(root) / 'viewer/ffdec_client.exe'
    staged = dest.with_name('ffdec_client.update')
    if remote:
        # Upload under an inert name before checking/replacing the exact EXE.
        local_stage = source.with_name(staged.name)
        shutil.copy2(source, local_stage)
        try:
            pair.upload([local_stage], str(dest.parent).replace(chr(92), '/'))
        finally:
            local_stage.unlink()
    else:
        shutil.copy2(source, staged)
    body = f"$ProgressPreference='SilentlyContinue'; $exe='{dest}'; $new='{staged}'; $bak=$exe+'.pre-latency'; "
    body += ("if (Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $exe}) {throw 'trial viewer is in use'}; "
             f"if ((Get-FileHash -LiteralPath $new).Hash -ne '{sha}') {{throw 'staging hash mismatch'}}; "
             "if (Test-Path -LiteralPath $bak) {throw 'backup exists'}; [IO.File]::Replace($new,$exe,$bak); "
             f"if ((Get-FileHash -LiteralPath $exe).Hash -ne '{sha}') {{throw 'deployed hash mismatch'}}; 'VIEWER_HASH_OK'")
    print('147' if remote else 'xj-f', pair.ps(body, remote=remote), flush=True)
