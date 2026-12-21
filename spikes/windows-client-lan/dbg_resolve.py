"""Can xj-f resolve 126k's nine-digit code through the broker?"""
import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
pkg = Path.home() / 'AppData/Local/hermes/cache/scratch/pkg/RemoteClientLanTrial'
sys.path.insert(0, str(pkg))
import lan_discovery


async def main():
    for code in ('905117209', '819080922'):
        try:
            addr = await asyncio.wait_for(lan_discovery.resolve(code, listen_address='192.168.6.2', timeout=4), timeout=8)
            print('RESOLVE', code, addr, flush=True)
        except Exception as exc:
            print('RESOLVE_FAIL', code, type(exc).__name__, exc, flush=True)


asyncio.run(main())
