"""Exercise the managed Windows process tree with the real TLS/D3D11 probe."""
import asyncio

from lan_engine import ManagedEngine
from probe_engine import ROOT, TOOLS, listeners
from probe_tls_engine import verify


async def main():
    engine = ManagedEngine(TOOLS, ROOT / 'spikes/windows-client-lan/out/vplenc-trial.exe', seconds=35)
    ports = ()
    try:
        ports = await engine.start()
        owners = listeners(ports)
        if set(owners) != set(ports) or any(host != '127.0.0.1' for host, _ in owners.values()):
            raise RuntimeError(f'unexpected listener ownership: {owners}')
        await verify(*ports)
    finally:
        engine.close()
        if ports and listeners(ports):
            raise RuntimeError('managed engine listener survived shutdown')
    print('MANAGED_ENGINE_CLEAN')


if __name__ == '__main__':
    asyncio.run(main())
