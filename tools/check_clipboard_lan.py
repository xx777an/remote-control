"""147 <-> xj-f test using only private Win32 clipboards and an ephemeral SSH tunnel."""
import asyncio
import ctypes as C
from pathlib import Path
import socket
import struct
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import clipboard_text as clip
from check_clipboard_win32 import private_clipboard

FIRST = '主控端 147 → 被控端 xj-f\r\n中文与 🚀'
SECOND = '被控端 xj-f → 主控端 147\r\n中文与 🌏'


def image_samples():
    pixels = bytes.fromhex('0102f0 05a007 f8090a') * (1920 * 1080 // 3)
    first = clip.DIB.pack(40, 1920, -1080, 1, 24, 0, len(pixels), 0, 0, 0, 0) + pixels
    pixels = bytes.fromhex('f00000ff 0000ff80 00ff0040') * (1280 * 720 // 3)
    second = (clip.DIB.pack(124, 1280, 720, 1, 32, 3, len(pixels), 0, 0, 0, 0)
              + struct.pack('<5I', 0xff0000, 0xff00, 0xff, 0xff000000, 0x73524742)
              + bytes(48) + struct.pack('<4I', 4, 0, 0, 0) + pixels)
    return first, second


class Scenario:
    def __init__(self, clipboard, controller):
        self.win = clipboard
        self.controller = controller
        self.seeded = not controller
        self.received = asyncio.Event()
        self.first, self.second = image_samples() if clipboard.images else (FIRST, SECOND)

    def baseline(self):
        self.win.baseline()

    def copy(self, text):
        w = self.win
        fmt, raw = self.format_data(text)
        assert w.open(w.hwnd)
        try:
            assert w.empty()
            assert w.put(fmt, w._memory(raw))
        finally:
            w.close()

    def format_data(self, value):
        w = self.win
        if isinstance(value, bytes):
            return (w.DIBV5 if value[0] == 124 else w.DIB), value
        return w.TEXT, value.encode('utf-16-le') + bytes(2)

    def poll(self):
        if not self.seeded:
            self.seeded = True
            self.copy(self.first)
        return self.win.poll()

    def apply(self, text):
        assert not self.received.is_set(), 'unexpected repeated update'
        assert text == (self.second if self.controller else self.first), 'payload mismatch'
        w = self.win
        if not w.apply(text):
            return False
        assert w.open(w.hwnd)
        try:
            assert w.available(w.marker)
            fmt, raw = self.format_data(text)
            handle = w.get(fmt)
            ptr = w.lock(handle)
            assert ptr
            try:
                assert C.string_at(ptr, len(raw)) == raw, 'Win32 readback mismatch'
            finally:
                w.unlock(handle)
        finally:
            w.close()
        self.received.set()
        if not self.controller:
            self.copy(self.second)
        return True


async def controller(port, pin, root, images):
    with private_clipboard(images=images) as clipboard:
        scenario = Scenario(clipboard, True)
        ctx = clip.tls_context(SimpleNamespace(mode='connect', ca=str(root / 'ca.pem'),
                cert=str(root / 'connect.pem'), key=str(root / 'connect.key')))
        rd, wr = await asyncio.open_connection('127.0.0.1', port, ssl=ctx, server_hostname='clip.test')
        task = asyncio.create_task(clip.exchange(rd, wr, scenario, expected_pin=pin, images=images))
        receipt = asyncio.create_task(scenario.received.wait())
        try:
            done, _ = await asyncio.wait((task, receipt), timeout=8, return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                task.result()
            assert receipt in done
            await asyncio.sleep(0.2)
            assert not task.done(), 'clipboard unexpectedly disconnected'
            print(f'{socket.gethostname()} CONTROLLER_PRIVATE_WIN32_READBACK_PASS bytes={len(scenario.second)}', flush=True)
        finally:
            for future in (task, receipt):
                future.cancel()
            await asyncio.gather(task, receipt, return_exceptions=True)


async def host(images):
    from test_clipboard_text import Trust

    identity = Path.home() / '.ssh/id_ed25519_147'
    target = 'Administrator@192.168.6.3'
    options = ['-i', str(identity), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4']
    ssh = ['ssh', *options, target]
    remote = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rtc-clip-' + uuid4().hex
    created = False
    Trust.setUpClass()
    try:
        cfg, pins = Trust.configs, Trust.pins
        folder = Path(__file__).resolve().parent
        files = [folder / s for s in ('check_clipboard_lan.py', 'check_clipboard_win32.py', 'clipboard_text.py')]
        files += [cfg['connect'].ca, cfg['connect'].cert, cfg['connect'].key]
        subprocess.run([*ssh, f'mkdir {remote.replace(chr(47), chr(92))}'], check=True, timeout=8)
        created = True
        subprocess.run(['scp', *options, *map(str, files), f'{target}:{remote}/'], check=True, timeout=15)
        with private_clipboard(images=images) as clipboard:
            scenario = Scenario(clipboard, False)
            finished = asyncio.get_running_loop().create_future()

            async def accept(rd, wr):
                try:
                    await clip.exchange(rd, wr, scenario, expected_pin=pins['connect'], images=images)
                except Exception as exc:
                    finished.set_exception(exc)
                else:
                    finished.set_result(None)

            async with await asyncio.start_server(accept, '127.0.0.1', 0, ssl=clip.tls_context(cfg['listen']),
                                                  ssl_handshake_timeout=5, ssl_shutdown_timeout=2) as server:
                port = server.sockets[0].getsockname()[1]
                cmd = f'py -3 {remote}/check_clipboard_lan.py {port} {pins["listen"]} {remote}'
                if images:
                    cmd += ' --images'
                args = ['ssh', *options, '-o', 'ExitOnForwardFailure=yes', '-R',
                        f'127.0.0.1:{port}:127.0.0.1:{port}', target, cmd]
                result = await asyncio.to_thread(subprocess.run, args, capture_output=True, text=True, timeout=15)
                print(result.stdout.strip())
                if result.returncode:
                    raise RuntimeError(result.stderr)
                await asyncio.wait_for(finished, 2)
                assert '147kf-59 CONTROLLER_PRIVATE_WIN32_READBACK_PASS' in result.stdout.lower().replace('controller_private_win32_readback_pass', 'CONTROLLER_PRIVATE_WIN32_READBACK_PASS')
                assert scenario.received.is_set()
                print(f'{socket.gethostname()} HOST_PRIVATE_WIN32_READBACK_PASS bytes={len(scenario.first)}')
    finally:
        Trust.doClassCleanups()
        if created:
            directory = remote.replace(chr(47), chr(92))
            subprocess.run([*ssh, f'rmdir /s /q {directory} & if exist {directory} (exit /b 1) else (echo FIXTURE_CLEAN)'],
                           check=True, timeout=8)


if __name__ == '__main__':
    args = [arg for arg in sys.argv[1:] if arg != '--images']
    images = '--images' in sys.argv[1:]
    if len(args) == 3:
        asyncio.run(controller(int(args[0]), args[1], Path(args[2]), images))
    else:
        assert not args
        asyncio.run(host(images))
