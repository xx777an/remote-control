"""S6.3: lazy OLE file content over the pinned clipboard session."""
import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

import clipboard_text as clip
import clipboard_filewire as wire

FILE_TAG = bytes([255, 70])
READ_CALLBACK = C.WINFUNCTYPE(W.BOOL, C.c_uint64, W.UINT, C.c_uint64, W.UINT, C.c_void_p)
DLL_PATH = Path(__file__).with_name('clipboard_virtual.dll')


def validate_runtime():
    """Validate the module without initializing OLE or reading the clipboard."""
    dll = C.WinDLL(str(DLL_PATH.resolve()))
    for name in ('cv_init', 'cv_pump', 'cv_clear', 'cv_done', 'cv_publish'):
        getattr(dll, name)


class ClipboardSTA:
    def __init__(self, images, read, *, dll=None):
        self.jobs = Queue()
        self.ready = Future()
        self.loop = asyncio.get_running_loop()
        self.read = read
        self.dll = Path(dll or DLL_PATH)
        self.callback = READ_CALLBACK(self._serve_stream)
        u = C.WinDLL('user32', use_last_error=True)
        k = C.WinDLL('kernel32', use_last_error=True)
        tid = clip.api(k, 'GetCurrentThreadId', W.DWORD)()
        self.desktop = clip.api(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)(tid)
        self.wake = clip.api(k, 'CreateEventW', W.HANDLE, C.c_void_p, W.BOOL, W.BOOL,
                             W.LPCWSTR)(None, False, False, None)
        if not self.wake:
            raise C.WinError(C.get_last_error())
        self.signal = clip.api(k, 'SetEvent', W.BOOL, W.HANDLE)
        self.close_handle = clip.api(k, 'CloseHandle', W.BOOL, W.HANDLE)
        self.worker = Thread(target=self._worker, args=(images,), daemon=True)
        try:
            self.worker.start()
        except BaseException:
            self.close_handle(self.wake)
            raise

    def _serve_stream(self, generation, index, offset, count, dest):
        request = self.read(generation, index, offset, count)
        future = None
        try:
            future = asyncio.run_coroutine_threadsafe(request, self.loop)
            data = future.result(7)
            if len(data) != count:
                return False
            C.memmove(dest, data, count)
            return True
        except Exception:
            if future is not None:
                future.cancel()
            else:
                request.close()
            return False

    def _worker(self, images):
        win = done = None
        try:
            u = C.WinDLL('user32', use_last_error=True)
            wait = clip.api(u, 'MsgWaitForMultipleObjectsEx', W.DWORD, W.DWORD,
                            C.POINTER(W.HANDLE), W.DWORD, W.DWORD, W.DWORD)
            event = W.HANDLE(self.wake)
            if not self.desktop or not clip.api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)(self.desktop):
                raise C.WinError(C.get_last_error())
            dll = C.WinDLL(str(self.dll.resolve()))
            init = clip.api(dll, 'cv_init', C.c_long)
            pump = clip.api(dll, 'cv_pump', None)
            clear = clip.api(dll, 'cv_clear', None)
            uninit = clip.api(dll, 'cv_done', None)
            publish = clip.api(dll, 'cv_publish', C.c_long, W.UINT, C.POINTER(W.LPCWSTR),
                               C.POINTER(C.c_uint64), C.c_uint64, READ_CALLBACK)
            result = init()
            if result < 0:
                raise OSError(f'OleInitialize: {result & 0xffffffff:#x}')
            done = uninit
            win = clip.WinClipboard(images=images, files=True)

            def poll():
                before = win.seen
                value = win.poll()
                return win.seen != before, win.seen, value

            def offer(generation, entries):
                if not entries:
                    # Don't swallow a newly copied local item when the clipboard isn't ours.
                    clear()
                    return True
                count = len(entries)
                names = (W.LPCWSTR * count)(*(entry[0] for entry in entries))
                sizes = (C.c_uint64 * count)(*(entry[1] for entry in entries))
                result = publish(count, names, sizes, generation, self.callback)
                if result >= 0:
                    win.baseline()
                return result >= 0

            methods = {'poll': poll, 'apply': win.apply, 'offer': offer, 'baseline': win.baseline}
            self.ready.set_result(None)
            while True:
                pump()
                try:
                    task = self.jobs.get_nowait()
                except Empty:
                    # Wake for queued COM calls or Python work instead of sleeping
                    # through Windows' coarse timer tick on each stream callback.
                    if wait(1, C.byref(event), 0xffffffff, 0x04ff, 4) == 0xffffffff:
                        raise C.WinError(C.get_last_error())
                    continue
                if task is None:
                    break
                method, args, reply = task
                if reply.set_running_or_notify_cancel():
                    try:
                        reply.set_result(methods[method](*args))
                    except Exception as exc:
                        reply.set_exception(exc)
        except Exception as exc:
            if not self.ready.done():
                self.ready.set_exception(exc)
            else:
                raise
        finally:
            if win is not None:
                win.destroy(win.hwnd)
            if done is not None:
                done()

    async def call(self, method, *args):
        result = Future()
        self.jobs.put((method, args, result))
        self.signal(self.wake)
        return await asyncio.wrap_future(result)

    async def close(self):
        self.jobs.put(None)
        self.signal(self.wake)
        await asyncio.to_thread(self.worker.join, 8)
        if self.worker.is_alive():
            raise OSError('clipboard STA did not stop')
        self.close_handle(self.wake)


class Source:
    """Only the current offer can serve bytes; all disk work is serialized."""
    def __init__(self):
        self.io = ThreadPoolExecutor(max_workers=1, thread_name_prefix='clip-files')
        self.generation = 0
        self.selection = None
        self.sequence = None
        self.clip_seq = clip.api(C.WinDLL('user32'), 'GetClipboardSequenceNumber', W.DWORD)

    async def run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.io, fn, *args)

    def replace(self, sequence, paths):
        previous, self.selection = self.selection, None
        if previous:
            previous.close()
        if paths:
            try:
                self.selection = wire.FileOffer(paths)
            except (OSError, ValueError):
                pass
        self.sequence = sequence
        if self.selection or previous:
            self.generation += 1
            return ('offer', self.generation, self.selection.entries if self.selection else ())
        return None

    def read(self, generation, index, offset, count, current_sequence):
        if (self.selection is None or generation != self.generation
                or current_sequence != self.sequence):
            return b''
        try:
            return self.selection.read(index, offset, count)
        except (OSError, ValueError, IndexError):
            return b''

    def close(self):
        try:
            self.io.submit(self.replace, None, ()).result()
        finally:
            self.io.shutdown()


class FileChannel:
    def __init__(self, reader, writer, *, images):
        self.rd, self.wr = reader, writer
        self.images = images
        self.lock = asyncio.Lock()
        self.pending = None
        self.usable = True
        self.remote_generation = 0
        self.remote_entries = ()
        self.updates = asyncio.Queue(maxsize=1)
        self.requests = asyncio.Queue(maxsize=1)
        self.written = 0
        self.source = Source()

    async def send(self, value=None, *, file=False):
        if file:
            body = wire.encode(value)
            packet = clip.HEADER.pack(len(body)) + body
        else:
            try:
                packet = clip.frame(value, images=self.images)
            except clip.InvalidFrame:
                return
        async with self.lock:
            self.wr.write(packet)
            await asyncio.wait_for(self.wr.drain(), 5)
            self.written = asyncio.get_running_loop().time()

    async def heartbeat(self):
        while True:
            if asyncio.get_running_loop().time() - self.written >= 2:
                await self.send()
            await asyncio.sleep(.5)

    async def read_remote(self, generation, index, offset, count):
        if (not self.usable or self.pending is not None or generation != self.remote_generation
                or not 0 <= index < len(self.remote_entries) or not 0 < count <= wire.CHUNK
                or count + offset > self.remote_entries[index][1]):
            return b''
        key = (generation, index, offset)
        done = asyncio.get_running_loop().create_future()
        self.pending = (key, count, done)
        try:
            async with asyncio.timeout(5):
                await self.send(('read', *key, count), file=True)
                return await done
        except (OSError, asyncio.CancelledError):
            # No protocol ambiguity from reusing a timed-out coordinate.
            self.usable = False
            return b''
        finally:
            self.pending = None

    def update(self, value):
        if self.updates.full():
            self.updates.get_nowait()
        self.updates.put_nowait(value)

    async def receive(self):
        decoder = (FILE_TAG, wire.MAX_BODY, wire.decode)
        while True:
            value = await clip.read_frame(self.rd, images=self.images, file_decoder=decoder)
            if value is None:
                continue
            if not isinstance(value, tuple):
                self.remote_entries = ()
                self.update(('clip', value))
                continue
            kind, generation, *rest = value
            if kind == 'offer':
                if generation <= self.remote_generation:
                    raise clip.InvalidFrame('stale clipboard offer')
                self.remote_generation = generation
                self.remote_entries = rest[0]
                self.update(value)
            elif kind == 'read':
                if self.requests.full():
                    raise clip.InvalidFrame('too many concurrent file reads')
                self.requests.put_nowait((generation, *rest))
            else:
                index, offset, payload = rest
                if not self.usable and self.pending is None:
                    continue
                if self.pending is None:
                    raise clip.InvalidFrame('unsolicited file data')
                key, count, done = self.pending
                if key != (generation, index, offset) or done.done() or len(payload) not in (0, count):
                    raise clip.InvalidFrame('file response mismatch')
                done.set_result(payload)

    async def serve(self):
        while True:
            generation, index, offset, count = await self.requests.get()
            current = self.source.clip_seq()
            data = await self.source.run(self.source.read, generation, index, offset, count, current)
            if data and current != self.source.clip_seq():
                data = b''
            await self.send(('data', generation, index, offset, data), file=True)

    async def apply(self, sta):
        while True:
            kind, *args = await self.updates.get()
            if kind == 'clip':
                await sta.call('offer', 0, ())  # remove only our own virtual object
            for _ in range(12):
                if await sta.call('offer' if kind == 'offer' else 'apply', *args):
                    break
                if not self.updates.empty():
                    break
                await asyncio.sleep(.04)

    async def poll(self, sta):
        while True:
            changed, sequence, value = await sta.call('poll')
            if changed:
                paths = value if isinstance(value, clip.FileSelection) else ()
                offer = await self.source.run(self.source.replace, sequence, paths)
                if offer:
                    await self.send(offer, file=True)
                if value is not None and not isinstance(value, clip.FileSelection):
                    await self.send(value)
            await asyncio.sleep(.04)

    def stop(self):
        self.usable = False
        self.remote_entries = ()
        if self.pending is not None and not self.pending[2].done():
            self.pending[2].set_result(b'')


async def exchange(rd, wr, *, pin, images=True):
    await _exchange(rd, wr, images=images, verify=lambda: clip.verify_peer(wr, pin))


async def exchange_broker_stream(rd, wr, *, authorized, images=True):
    """Use only after the broker's proof is bound to these exact streams."""
    def verify():
        if not authorized():
            raise ConnectionError('clipboard has no live authenticated broker lease')
    await _exchange(rd, wr, images=images, verify=verify)


async def _exchange(rd, wr, *, images, verify):
    channel = sta = None
    try:
        verify()
        wr.write(clip.FILE_HELLO)
        await asyncio.wait_for(wr.drain(), 5)
        if await asyncio.wait_for(rd.readexactly(len(clip.FILE_HELLO)), 5) != clip.FILE_HELLO:
            raise clip.InvalidFrame('unsupported clipboard protocol')
        verify()
        channel = FileChannel(rd, wr, images=images)
        sta = ClipboardSTA(images, channel.read_remote)
        await asyncio.wrap_future(sta.ready)
        async with asyncio.TaskGroup() as tasks:
            for job in (channel.receive(), channel.serve(), channel.heartbeat(),
                        channel.poll(sta), channel.apply(sta)):
                tasks.create_task(job)
    except* asyncio.IncompleteReadError:
        pass
    finally:
        if channel:
            channel.stop()
        # Peer EOF can start cleanup before the lease owner cancels this task.
        # Don't let that cancellation skip the STA's CloseHandle after its join,
        # or let the lease finish while this generation still owns resources.
        cleanup = asyncio.create_task(_close_exchange(channel, sta, wr))
        cancelled = None
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as exc:
                cancelled = exc
        cleanup.result()
        if cancelled is not None:
            raise cancelled


async def _close_exchange(channel, sta, wr):
    try:
        if sta:
            await sta.close()
    finally:
        try:
            if channel:
                await asyncio.to_thread(channel.source.close)
        finally:
            wr.close()
            try:
                await wr.wait_closed()
            except OSError:
                pass
