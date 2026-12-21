"""Bounded private RPC to the Go TLS owner, on inherited child stdio."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess

MAX_LINE = 8192
PIPE_TIMEOUT = 3


def unique_pairs(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate broker field')
    return obj


class BrokerPipe:
    def __init__(self, process):
        self.process = process
        self._send_lock = asyncio.Lock()
        self._recv_lock = asyncio.Lock()
        self._close_lock = asyncio.Lock()
        self._closing = False

    @classmethod
    async def start(cls, executable, *args):
        exe = Path(executable)
        if not exe.is_absolute():
            raise ValueError('broker executable must be an absolute path')
        exe = exe.resolve(strict=True)
        env = {k: v for k, v in os.environ.items() if k.upper() not in ('GODEBUG', 'GOTRACEBACK')}
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            str(exe), *args, cwd=exe.parent, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, limit=MAX_LINE))
        try:
            return cls(await asyncio.shield(launch))
        except asyncio.CancelledError:
            # A Windows process may exist before the asyncio handle is returned.
            child = cls(await asyncio.shield(launch))
            await child.close()
            raise

    async def send(self, op, **fields):
        raw = json.dumps(dict(op=op, **fields), ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
        if len(raw) >= MAX_LINE:
            raise ValueError('broker command too large')
        async with asyncio.timeout(PIPE_TIMEOUT):
            async with self._send_lock:
                if self.process.returncode is not None or (self._closing and op != 'quit'):
                    raise ConnectionError('broker closed')
                self.process.stdin.write(raw + bytes([10]))
                await self.process.stdin.drain()

    async def receive(self):
        async with self._recv_lock:
            try:
                raw = await self.process.stdout.readline()
                if not raw or len(raw) > MAX_LINE or raw[-1] != 10:
                    raise ValueError
                event = json.loads(raw, object_pairs_hook=unique_pairs)
                if not isinstance(event, dict) or not isinstance(event.get('event'), str):
                    raise ValueError
                return event
            except (ValueError, UnicodeError, RecursionError):
                raise ConnectionError('invalid or missing broker receipt') from None

    async def _drain_after_close(self):
        async with self._recv_lock:
            while await self.process.stdout.read(16384):
                pass

    async def close(self):
        # The caller must stop reading events before closing this owner.
        async with self._close_lock:
            if self._closing:
                return
            self._closing = True
            proc = self.process
            drain = asyncio.create_task(self._drain_after_close())
            try:
                with suppress(OSError):
                    async with asyncio.timeout(0.5):
                        await self.send('quit')
            finally:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), 1.5)
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await asyncio.wait_for(proc.wait(), 1.5)
                finally:
                    drain.cancel()
                    await asyncio.gather(drain, return_exceptions=True)
