"""Real active displays: independent HTTP streams, stable encoders, lease cleanup."""
import asyncio
import http.client
import json
import re
import struct
import time

from lan_engine import ManagedEngine
from probe_engine import ROOT, TOOLS, listeners


def call(port, path):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        conn.request('GET', path)
        with conn.getresponse() as response:
            assert response.status == 200, (path, response.status)
            return response.read()
    finally:
        conn.close()


def first_idr(port, output):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=6)
    try:
        conn.request('GET', f'/live?n={output}')
        with conn.getresponse() as response:
            assert response.status == 200, (output, response.status)
            size, _ = struct.unpack('<IQ', response.read(12))
            assert 0 < size <= 16 * 1024 * 1024, (output, size)
            data = response.read(size)
            assert len(data) == size, (output, size, len(data))
            types = {m[1][0] & 31 for m in re.finditer(bytes((0, 0, 1)) + b'(.)', data, re.S)}
            assert {5, 7, 8} <= types, (output, types)
    finally:
        conn.close()


def selected_stream_switches(port, before, after):
    call(port, f'/output?n={before}')
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        conn.request('GET', '/live')
        with conn.getresponse() as response:
            assert response.status == 200
            assert len(response.read(12)) == 12
            call(port, f'/output?n={after}')
            deadline = time.monotonic() + 3
            while response.read1(65536):
                assert time.monotonic() < deadline, 'old selected stream never closed'
        first_idr(port, after)
    finally:
        conn.close()


async def main():
    engine = ManagedEngine(TOOLS, ROOT / 'spikes/windows-client-lan/out/vplenc-trial.exe', seconds=45)
    ports = ()
    try:
        ports = await engine.start()
        http = ports[0]
        _, *outputs = map(int, (await asyncio.to_thread(call, http, '/display-tabs')).split())
        assert len(outputs) >= 2, outputs
        async def status():
            return json.loads(await asyncio.to_thread(call, http, '/warm-status'))
        before = await status()
        assert set(before) == set(map(str, outputs)), before
        await asyncio.gather(*(asyncio.to_thread(first_idr, http, i) for i in outputs))
        await asyncio.to_thread(selected_stream_switches, http, *outputs[:2])
        for i in outputs[::-1]:
            selected = json.loads(await asyncio.to_thread(call, http, f'/output?n={i}'))
            assert selected == {'output': i, 'restarting': False}, selected
        # Outlast the old UDP viewer-idle expiry with no video subscriber.
        await asyncio.sleep(6.5)
        after = await status()
        assert len({v['pid'] for v in before.values()}) == len(outputs), before
        assert all(after[k]['pid'] == v['pid'] and after[k]['running'] and after[k]['frames'] > 0
                   for k, v in before.items()), after
        print('WARM_HTTP_REAL', outputs, {k: v['frames'] for k,v in after.items()}, flush=True)
    finally:
        engine.close()
    assert not listeners(ports)
    print('WARM_HTTP_CLEAN', flush=True)


if __name__ == '__main__':
    asyncio.run(main())
