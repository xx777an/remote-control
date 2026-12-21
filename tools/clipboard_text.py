"""Win32 Unicode text and opt-in screenshot sync over pinned mTLS."""
import argparse
import asyncio
import ctypes as C
from ctypes import wintypes as W
import hashlib
import hmac
import re
import ssl
import struct
import sys
import time

MAX_TEXT = 1024 * 1024  # UTF-8 bytes, not characters
HELLO = b'RTC-CLIP-TEXT/1'
IMAGE_HELLO = b'RTC-CLIP-DATA/2'
FILE_HELLO = b'RTC-CLIP-DATA/3'
IMAGE_TAG = bytes([255, 73])  # cannot prefix valid UTF-8
MAX_IMAGE = 32 * 1024 * 1024 + 124
HEADER = struct.Struct('!I')
DIB = struct.Struct('<IiiHHIIiiII')


class InvalidFrame(ValueError):
    pass


def checked_dib(data, *, local=False):
    """Accept only packed, uncompressed 24/32-bit DIB screenshots."""
    if not DIB.size <= len(data) <= MAX_IMAGE:
        raise InvalidFrame('invalid DIB size')
    head, width, height, planes, bpp, compression, size, _, _, used, _ = DIB.unpack_from(data)
    if (head not in (40, 124) or not 1 <= width <= 8192 or not 1 <= abs(height) <= 8192
            or planes != 1 or bpp not in (24, 32) or used != 0):
        raise InvalidFrame('unsupported DIB layout')
    masks = (0, 0, 0, 0)
    if compression == 3 and head == 124 and bpp == 32 and len(data) >= 124:
        masks = struct.unpack_from('<4I', data, 40)
        if masks[:3] != (0xff0000, 0xff00, 0xff) or masks[3] not in (0, 0xff000000):
            raise InvalidFrame('unsupported DIB masks')
    elif compression != 0:
        raise InvalidFrame('unsupported DIB compression')
    pixels = ((width * bpp + 31) // 32) * 4 * abs(height)
    end = head + pixels
    if end > len(data) or (not local and end != len(data)) or size not in (0, pixels):
        raise InvalidFrame('DIB length does not match dimensions')
    header = DIB.pack(head, width, height, 1, bpp, compression, pixels, 0, 0, 0, 0)
    if head == 124:
        cs, = struct.unpack_from('<I', data, 56)
        if cs not in (0, 0x73524742, 0x57696e20) or any(data[112:120]):
            raise InvalidFrame('unsupported DIB color profile')
        header += struct.pack('<5I', *masks, 0x73524742) + bytes(48) + struct.pack('<4I', 4, 0, 0, 0)
    return header + data[head:end]


def frame(text, *, images=False):
    if text is None:
        return HEADER.pack(0)  # heartbeat, never clears the peer clipboard
    if isinstance(text, bytes):
        if not images:
            raise InvalidFrame('image sync disabled')
        data = IMAGE_TAG + checked_dib(text)
        return HEADER.pack(len(data)) + data
    if not text or len(text) > MAX_TEXT or chr(0) in text:
        raise InvalidFrame('invalid clipboard text')
    try:
        data = text.encode('utf-8', errors='strict')
    except UnicodeError:
        raise InvalidFrame('invalid clipboard text') from None
    if len(data) > MAX_TEXT:
        raise InvalidFrame('clipboard text too large')
    return HEADER.pack(len(data)) + data


async def read_frame(reader, *, images=False, file_decoder=None):
    size, = HEADER.unpack(await asyncio.wait_for(reader.readexactly(HEADER.size), 10))
    base_limit = MAX_IMAGE + len(IMAGE_TAG) if images else MAX_TEXT
    if size > max(base_limit, file_decoder[1] if file_decoder else 0):
        raise InvalidFrame('clipboard frame too large')
    if not size:
        return None
    async with asyncio.timeout(5):
        prefix = await reader.readexactly(min(size, len(IMAGE_TAG))) if images or file_decoder else b''
        if file_decoder and prefix == file_decoder[0]:
            _, limit, decode = file_decoder
            if size > limit:
                raise InvalidFrame('file frame too large')
            return decode(prefix + await reader.readexactly(size - len(prefix)))
        if images and prefix == IMAGE_TAG:
            return checked_dib(await reader.readexactly(size - len(prefix)))
        if size > MAX_TEXT:
            raise InvalidFrame('clipboard text too large')
        body = prefix + await reader.readexactly(size - len(prefix))
    try:
        text = body.decode('utf-8', errors='strict')
    except UnicodeError:
        raise InvalidFrame('malformed UTF-8') from None
    if chr(0) in text:
        raise InvalidFrame('embedded NUL')
    return text


def verify_peer(writer, expected_pin):
    tls = writer.get_extra_info('ssl_object')
    cert = tls.getpeercert(binary_form=True) if tls else None
    if not cert or not hmac.compare_digest(hashlib.sha256(cert).hexdigest(), expected_pin):
        raise ssl.SSLError('unexpected clipboard peer certificate')


async def exchange(reader, writer, clipboard, *, expected_pin=None, images=False):
    async def send():
        last_write = time.monotonic()
        while True:
            text = clipboard.poll()
            packet = None
            if text is not None:
                try:
                    packet = frame(text, images=images)
                except InvalidFrame:
                    pass  # local unsupported content must not stop the session
            if packet is not None or time.monotonic() - last_write >= 2:
                writer.write(packet if packet is not None else frame(None))
                await asyncio.wait_for(writer.drain(), 5)
                last_write = time.monotonic()
            await asyncio.sleep(0.04)

    async def receive():
        while True:
            text = await read_frame(reader, images=images)
            if text is None:
                continue
            for _ in range(12):
                if clipboard.apply(text):
                    break
                await asyncio.sleep(0.04)

    try:
        if expected_pin is not None:
            verify_peer(writer, expected_pin)
        # Existing clipboard contents are not replayed when a connection opens.
        clipboard.baseline()
        hello = IMAGE_HELLO if images else HELLO
        writer.write(hello)
        await asyncio.wait_for(writer.drain(), 5)
        if await asyncio.wait_for(reader.readexactly(len(hello)), 5) != hello:
            raise InvalidFrame('unsupported clipboard protocol')
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(send())
            tasks.create_task(receive())
    except* asyncio.IncompleteReadError:
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


class FileSelection(tuple):
    """Local CF_HDROP paths, never serialized as ordinary clipboard text."""


class WinClipboard:
    """All Win32 clipboard work on one thread with an HWND owner and eager data."""
    TEXT = 13  # CF_UNICODETEXT
    FILES = 15  # CF_HDROP: do not send file selections as text
    DIB = 8  # CF_DIB
    DIBV5 = 17  # CF_DIBV5
    MAX_UTF16 = MAX_TEXT * 2 + 2

    def __init__(self, *, images=False, files=False):
        self.images = images
        self.files = files
        u = C.WinDLL('user32', use_last_error=True)
        k = C.WinDLL('kernel32', use_last_error=True)
        handle, uint, size = W.HANDLE, W.UINT, C.c_size_t
        clipboard = lambda name, result, *args: api(u, name, result, *args)
        self.open = clipboard('OpenClipboard', W.BOOL, W.HWND)
        self.close = clipboard('CloseClipboard', W.BOOL)
        self.empty = clipboard('EmptyClipboard', W.BOOL)
        self.seq = clipboard('GetClipboardSequenceNumber', W.DWORD)
        self.available = clipboard('IsClipboardFormatAvailable', W.BOOL, uint)
        self.enumerate = clipboard('EnumClipboardFormats', uint, uint)
        self.get = clipboard('GetClipboardData', handle, uint)
        self.put = clipboard('SetClipboardData', handle, uint, handle)
        self.destroy = clipboard('DestroyWindow', W.BOOL, W.HWND)
        register = clipboard('RegisterClipboardFormatW', uint, W.LPCWSTR)
        self.marker = register('Hermes.RemoteControl.ClipboardText.Owner.v1')
        self.no_monitor = register('ExcludeClipboardContentFromMonitorProcessing')
        self.file_descriptor = register('FileGroupDescriptorW')
        if not self.marker or not self.no_monitor or not self.file_descriptor:
            raise C.WinError(C.get_last_error())
        create = clipboard('CreateWindowExW', W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR,
                           W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int, W.HWND,
                           W.HMENU, W.HINSTANCE, W.LPVOID)
        self.hwnd = create(0, 'STATIC', None, 0, 0, 0, 0, 0, None, None, None, None)
        if not self.hwnd:
            raise C.WinError(C.get_last_error())
        self.alloc = api(k, 'GlobalAlloc', handle, uint, size)
        self.lock = api(k, 'GlobalLock', W.LPVOID, handle)
        self.unlock = api(k, 'GlobalUnlock', W.BOOL, handle)
        self.size = api(k, 'GlobalSize', size, handle)
        self.free = api(k, 'GlobalFree', handle, handle)
        if files:
            self.drag_query = api(C.WinDLL('shell32'), 'DragQueryFileW', uint,
                                  handle, uint, W.LPWSTR, uint)
        self.baseline()

    def baseline(self):
        self.seen = self.seq()

    def poll(self, force=False):
        if (not force and self.seq() == self.seen) or not self.open(self.hwnd):
            return None
        try:
            if not force and self.available(self.marker):
                return None
            if self.available(self.FILES):
                if self.files:
                    return self._read_file_selection()
                return None
            if self.available(self.file_descriptor):
                return None  # descriptor-only selections are not local disk paths
            if self.images:
                fmt = self.enumerate(0)
                while fmt:
                    if fmt in (self.DIB, self.DIBV5):
                        image = self._read_dib(fmt)
                        if image is not None:
                            return image
                    fmt = self.enumerate(fmt)
            if not self.available(self.TEXT):
                return None
            value = self.get(self.TEXT)
            if not value:
                return None
            size = self.size(value)
            ptr = self.lock(value) if 2 <= size <= self.MAX_UTF16 else None
            if not ptr:
                return None
            try:
                raw = C.string_at(ptr, size - size % 2)
                # NUL must start on a UTF-16 code unit boundary.
                end = raw.find(bytes(2))
                while end >= 0 and end % 2:
                    end = raw.find(bytes(2), end + 1)
                if end <= 0:
                    return None
                return raw[:end].decode('utf-16-le', errors='strict')
            except UnicodeError:
                return None
            finally:
                self.unlock(value)
        finally:
            self.seen = self.seq()
            self.close()

    def _read_file_selection(self):
        handle = self.get(self.FILES)
        count = self.drag_query(handle, 0xffffffff, None, 0) if handle else 0
        if not 1 <= count <= 32:
            return FileSelection()
        paths = []
        for index in range(count):
            length = self.drag_query(handle, index, None, 0)
            if not 1 <= length <= 32767:
                return FileSelection()
            path = C.create_unicode_buffer(length + 1)
            if self.drag_query(handle, index, path, length + 1) != length:
                return FileSelection()
            paths.append(path.value)
        return FileSelection(paths)

    def _read_dib(self, fmt):
        handle = self.get(fmt)
        size = self.size(handle) if handle else 0
        ptr = self.lock(handle) if DIB.size <= size <= MAX_IMAGE else None
        if not ptr:
            return None
        try:
            return checked_dib(C.string_at(ptr, size), local=True)
        except InvalidFrame:
            return None
        finally:
            self.unlock(handle)

    def _memory(self, body):
        value = self.alloc(2, len(body))  # GMEM_MOVEABLE, required by SetClipboardData
        if not value:
            raise C.WinError(C.get_last_error())
        ptr = self.lock(value)
        if not ptr:
            self.free(value)
            raise C.WinError(C.get_last_error())
        C.memmove(ptr, body, len(body))
        self.unlock(value)
        return value

    def apply(self, text):
        if isinstance(text, bytes):
            if not self.images:
                raise InvalidFrame('image sync disabled')
            data = checked_dib(text)
            fmt = self.DIBV5 if data[0] == 124 else self.DIB
        else:
            fmt, data = self.TEXT, text.encode('utf-16-le') + bytes(2)
        if not self.open(self.hwnd):
            return False
        pending = {}
        try:
            for fmt, data in ((self.marker, b'RTC1'), (self.no_monitor, b'RTC1'),
                              (fmt, data)):
                pending[fmt] = self._memory(data)
            if not self.empty():
                raise C.WinError(C.get_last_error())
            for fmt in tuple(pending):
                if not self.put(fmt, pending[fmt]):
                    raise C.WinError(C.get_last_error())
                del pending[fmt]  # Windows owns it now
            self.seen = self.seq()
            return True
        finally:
            for value in pending.values():
                self.free(value)
            self.close()

    def apply_files(self, paths):
        """Publish local copies as CF_HDROP so Explorer and other apps can paste them."""
        if not self.files:
            raise InvalidFrame('file sync disabled')
        import os
        import shutil
        import tempfile
        import time as _time
        from pathlib import Path
        limit = 16
        total_cap = 128 * 1024 * 1024
        base = Path(tempfile.gettempdir()) / 'HermesRemoteClipboard'
        base.mkdir(parents=True, exist_ok=True)
        try:
            cutoff = _time.time() - 7 * 86400
            for old in base.iterdir():
                try:
                    if old.is_file() and old.stat().st_mtime < cutoff:
                        old.unlink()
                except OSError:
                    pass
        except OSError:
            pass
        kept, total = [], 0
        for raw in list(paths)[:limit]:
            try:
                src = Path(raw)
                if not src.is_file():
                    continue
                size = src.stat().st_size
            except OSError:
                continue
            if size < 0 or total + size > total_cap:
                continue
            name = ''.join(ch for ch in src.name if ord(ch) >= 32 and ch not in '/\\:*?"<>|').strip()
            if not name or name in ('.', '..'):
                name = 'file'
            dst = base / name
            stem, suffix = Path(name).stem, Path(name).suffix
            n = 1
            while dst.exists():
                dst = base / (stem + ' (' + str(n) + ')' + suffix)
                n += 1
            try:
                shutil.copyfile(src, dst)
            except OSError:
                continue
            kept.append(str(dst.resolve()))
            total += size
        if not kept:
            return False
        data = struct.pack('<Iiiii', 20, 0, 0, 0, 1) + ('\0'.join(kept) + '\0\0').encode('utf-16-le')
        if not self.open(self.hwnd):
            return False
        pending = {}
        try:
            for fmt, body in ((self.marker, b'RTC1'), (self.no_monitor, b'RTC1'), (self.FILES, data)):
                pending[fmt] = self._memory(body)
            if not self.empty():
                raise C.WinError(C.get_last_error())
            for fmt in tuple(pending):
                if not self.put(fmt, pending[fmt]):
                    raise C.WinError(C.get_last_error())
                del pending[fmt]
            self.seen = self.seq()
            return True
        finally:
            for value in pending.values():
                self.free(value)
            self.close()


def tls_context(args):
    server = args.mode == 'listen'
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=args.ca)
    ctx.load_cert_chain(args.cert, args.key)
    return ctx


async def run(args):
    ctx = tls_context(args)
    clipboard = WinClipboard()
    active = False

    async def accept(reader, writer):
        nonlocal active
        if active:
            writer.close()
            return
        active = True
        try:
            await exchange(reader, writer, clipboard, expected_pin=args.peer_pin)
        except (OSError, ValueError, ExceptionGroup) as exc:
            print('clipboard connection closed:', type(exc).__name__, file=sys.stderr, flush=True)
        finally:
            active = False

    try:
        if args.mode == 'listen':
            async with await asyncio.start_server(accept, args.address, args.port, ssl=ctx,
                                                 ssl_handshake_timeout=5, ssl_shutdown_timeout=2) as srv:
                await srv.serve_forever()
        else:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(
                args.address, args.port, ssl=ctx, server_hostname=args.server_name,
                ssl_handshake_timeout=5, ssl_shutdown_timeout=2), 8)
            await exchange(reader, writer, clipboard, expected_pin=args.peer_pin)
    finally:
        clipboard.destroy(clipboard.hwnd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('listen', 'connect'))
    parser.add_argument('--address', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8853)
    parser.add_argument('--ca', required=True)
    parser.add_argument('--cert', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--peer-pin', required=True, help='peer leaf DER SHA-256 (64 hexadecimal digits)')
    parser.add_argument('--server-name', help='hostname expected in the server certificate')
    args = parser.parse_args()
    if not re.fullmatch('[0-9a-fA-F]{64}', args.peer_pin):
        parser.error('--peer-pin must be a SHA-256 hex digest')
    args.peer_pin = args.peer_pin.lower()
    if args.mode == 'connect' and not args.server_name:
        parser.error('connect requires --server-name')
    if sys.platform != 'win32':
        parser.error('requires Windows')
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, ExceptionGroup) as exc:
        parser.exit(1, f'clipboard connection failed: {type(exc).__name__}\n')


if __name__ == '__main__':
    main()
