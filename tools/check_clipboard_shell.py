"""Run Windows Shell copy/paste against only our private fixture clipboard."""
import asyncio
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
from tempfile import TemporaryDirectory

import clipboard_file_session as files
from check_clipboard_files_lan import pump_owner_window
from check_clipboard_win32 import private_clipboard
import clipboard_text as clip


async def run():
    ole = C.OleDLL('ole32')
    dll = C.WinDLL(str(Path(__file__).with_name('clipboard_shell_fixture.dll')))
    copy, paste = [clip.api(dll, 'fixture_' + s, C.c_long, W.LPCWSTR) for s in ('copy', 'paste')]
    expected = bytes(range(251)) * 2190

    async def read(generation, index, offset, length):
        calls.append(length)
        return expected[offset:offset+length]

    with private_clipboard() as win, TemporaryDirectory() as temp:
        root = Path(temp)
        source, target = [root / s for s in ('source', 'target')]
        source.mkdir()
        target.mkdir()
        (source/'shell-copy.bin').write_bytes(expected)
        calls = []
        sta = files.ClipboardSTA(True, read)
        await asyncio.wrap_future(sta.ready)
        pump = asyncio.create_task(pump_owner_window())
        ole.OleInitialize(None)
        try:
            hr = copy(str(source/'shell-copy.bin'))
            print('SHELL_COPY', hex(hr & 0xffffffff), 'HDROP', win.available(win.FILES),
                  'FD', win.available(win.file_descriptor), flush=True)
            changed, sequence, value = await sta.call('poll')
            assert changed and value and Path(value[0]).resolve() == (source/'shell-copy.bin').resolve(), (changed, repr(value))
            assert await sta.call('offer', 1, (('shell-paste.bin', len(expected)),))
            def consume():
                u = C.WinDLL('user32')
                assert clip.api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)(sta.desktop)
                ole.OleInitialize(None)
                try:
                    return paste(str(target))
                finally:
                    clip.api(ole, 'OleUninitialize', None)()
            hr = await asyncio.wait_for(asyncio.to_thread(consume), 12)
            print('SHELL_PASTE', hex(hr & 0xffffffff), 'READS', len(calls), flush=True)
            result = target/'shell-paste.bin'
            for _ in range(100):
                if result.is_file() and result.stat().st_size == len(expected):
                    break
                await asyncio.sleep(.05)
            assert result.is_file(), 'Shell paste did not create the destination file'
            assert result.read_bytes() == expected
            print('SHELL_PASTE_BYTE_EXACT', flush=True)
        finally:
            await sta.close()
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
            clip.api(ole, 'OleUninitialize', None)()


if __name__ == '__main__':
    asyncio.run(run())
