"""Public, bounded WebSocket handshake probe; no pairing or remote access."""
import asyncio
import logging
import os
from pathlib import Path
import ssl
from aiohttp import web
from websockets.asyncio.client import connect
from signal_server import create_app

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
PAGE = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>手机信令测试</title><h1>手机信令测试</h1><p id="status">网页已到达，正在握手…</p><script>
const status = document.getElementById('status');
const ws = new WebSocket('wss://' + location.host + '/ws-check');
let opened = false, received = false;
ws.onopen = () => { opened = true; status.textContent = '握手成功，正在等服务器回执…'; };
ws.onmessage = e => { if (e.data === 'ok') { received = true; status.textContent = '握手成功，已收到服务器回执'; } };
ws.onclose = e => { if (!received) status.textContent = opened ? '握手成功，但未收到回执（' + e.code + '）' : '网页可达，但 WebSocket 握手失败（' + e.code + '）'; };
</script></html>'''

AUTH_PAGE = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>手机授权信令测试</title><h1>手机授权信令测试</h1><form><input id="code" inputmode="numeric" autocomplete="off" placeholder="临时测试码" required><button>验证</button></form><p id="out"></p><script>
const out = document.querySelector('#out');
document.querySelector('form').onsubmit = e => {
  e.preventDefault();
  const button = document.querySelector('button');
  button.disabled = true;
  out.textContent = '正在验证…';
  let joined = false;
  const ws = new WebSocket('wss://' + location.host + '/signal?' + new URLSearchParams({role:'viewer',token:document.querySelector('#code').value.trim()}));
  ws.onopen = () => { joined = true; out.textContent = '授权握手成功，等待电脑端…'; };
  ws.onmessage = e => { if (JSON.parse(e.data).type === 'ready') { out.textContent = '授权成功，手机与电脑均已入会'; ws.close(); } };
  ws.onclose = () => { button.disabled = false; if (!joined) out.textContent = '授权握手失败'; };
};
</script></html>'''

async def auth_index(request):
    logging.info('authorized test page requested')
    return web.Response(text=AUTH_PAGE, content_type='text/html', headers={'Cache-Control':'no-store', 'Referrer-Policy':'no-referrer'})

async def index(request):
    logging.info('page requested')
    return web.Response(text=PAGE, content_type='text/html', headers={'Cache-Control':'no-store', 'Referrer-Policy':'no-referrer'})

async def check(request):
    if request.headers.get('Origin') != 'https://hs.xjann.cn:18765':
        logging.info('handshake rejected: origin')
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=128, compress=False)
    if not ws.can_prepare(request).ok:
        logging.info('handshake rejected: upgrade')
        raise web.HTTPBadRequest()
    async with asyncio.timeout(4):
        await ws.prepare(request)
        await ws.send_str('ok')
        logging.info('handshake accepted; receipt sent')
        await ws.close()
    return ws

async def main():
    cert = Path.home() / 'matrix/acme/hs.xjann.cn_ecc'
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(cert / 'fullchain.cer', cert / 'hs.xjann.cn.key')
    token = os.environ.get('WSS_TEST_CODE')
    app = create_app(token, diagnostics=True) if token else web.Application(client_max_size=1024)
    if token:
        app.router.add_get('/ws-auth', auth_index)
    app.router.add_get('/ws-smoke', index)
    app.router.add_get('/ws-check', check)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
    await runner.setup()
    try:
        await web.TCPSite(runner, '192.168.6.2', 18765, ssl_context=tls, backlog=16).start()
        if token:
            origin = 'https://hs.xjann.cn:18765'
            async with connect('wss://hs.xjann.cn:18765/signal?role=host&token=' + token, host='192.168.6.2', origin=origin, proxy=None, open_timeout=5) as host:
                import json
                assert json.loads(await asyncio.wait_for(host.recv(), 5)) == {'type': 'waiting'}
                logging.info('WSS_AUTH_HOST_READY')
                await asyncio.sleep(600)
        else:
            logging.info('WSS_SMOKE_READY')
            await asyncio.sleep(600)
    finally:
        await runner.cleanup()

if __name__ == '__main__':
    asyncio.run(main())
