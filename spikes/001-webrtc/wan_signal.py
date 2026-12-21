"""Bounded HTTPS test endpoint; no capture or remote input."""
import asyncio
import logging
import os
from pathlib import Path
import secrets
import ssl
from aiohttp import web
from signal_server import create_app

ROOT = Path(__file__).parent


async def main():
    cert = Path.home() / 'matrix/acme/hs.xjann.cn_ecc'
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(cert / 'fullchain.cer', cert / 'hs.xjann.cn.key')
    token = secrets.token_hex(24)
    runner = web.AppRunner(create_app(token, diagnostics=True), access_log=None, shutdown_timeout=2)
    await runner.setup()
    try:
        await web.TCPSite(runner, '192.168.6.2', 18765, ssl_context=tls).start()
        with (ROOT / 'wan-links.txt').open('w', encoding='ascii') as f:
            for mode in ('direct', 'relay', 'auto'):
                for role in ('host', 'viewer'):
                    f.write(f'{mode} {role}: https://hs.xjann.cn:18765/?mode={mode}#{role}:{token}:wanprobe:{os.environ["PROBE_TURN_PASSWORD"]}\n')
        print('HTTPS_READY', flush=True)
        await asyncio.sleep(1800)
    finally:
        await runner.cleanup()
        (ROOT / 'wan-links.txt').unlink(missing_ok=True)


if __name__ == '__main__':
    logging.getLogger('signal_server').setLevel(logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logging.getLogger('signal_server').addHandler(handler)
    asyncio.run(main())
