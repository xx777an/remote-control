"""Start a fresh viewer proof process for the loopback-only test fixture."""
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

from yarl import URL


async def prove_in_process(path, url, ca, host_id, scope):
    payload = json.dumps([str(path), str(url), ca, str(host_id), scope]).encode('utf-8')
    worker = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        await asyncio.wait_for(worker.communicate(payload), 10)
    finally:
        if worker.returncode is None:
            worker.kill()
            await worker.wait()
    if worker.returncode not in (0, 3):
        raise RuntimeError(f'device proof worker failed ({worker.returncode})')
    return worker.returncode == 0


async def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '004-desktop'))
    from device_proof_http import prove
    from device_proof_tls import open_proof_client
    from windows_identity import WindowsIdentity

    path, address, ca, host_id, scope = json.loads(sys.stdin.buffer.read(8193))
    url = URL(address)
    if url.host != '127.0.0.1' or not Path(path).is_file():
        raise ValueError('expected a local fixture and an existing device identity')
    device = WindowsIdentity(path)
    async with open_proof_client(url, ca) as client:
        return 0 if await prove(client, device, UUID(host_id), scope) else 3


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
