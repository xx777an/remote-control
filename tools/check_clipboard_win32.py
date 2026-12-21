"""Exercise the real clipboard inside a private window station, never WinSta0."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
from uuid import uuid4

from clipboard_text import WinClipboard, api, frame


@contextmanager
def private_clipboard(*, images=False):
    u = C.WinDLL('user32', use_last_error=True)
    k = C.WinDLL('kernel32', use_last_error=True)
    old_station = api(u, 'GetProcessWindowStation', W.HANDLE)()
    thread = api(k, 'GetCurrentThreadId', W.DWORD)()
    old_desktop = api(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)(thread)
    create_station = api(u, 'CreateWindowStationW', W.HANDLE, W.LPCWSTR,
                         W.DWORD, W.DWORD, W.LPVOID)
    set_station = api(u, 'SetProcessWindowStation', W.BOOL, W.HANDLE)
    create_desktop = api(u, 'CreateDesktopW', W.HANDLE, W.LPCWSTR, W.LPCWSTR,
                         W.LPVOID, W.DWORD, W.DWORD, W.LPVOID)
    set_desktop = api(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)
    close_station = api(u, 'CloseWindowStation', W.BOOL, W.HANDLE)
    close_desktop = api(u, 'CloseDesktop', W.BOOL, W.HANDLE)
    private_station = create_station('RTCClip-' + uuid4().hex, 0, 0xF037F, None)
    if not private_station:
        raise C.WinError(C.get_last_error())
    desktop = None
    clipboard = None
    try:
        if not set_station(private_station):
            raise C.WinError(C.get_last_error())
        desktop = create_desktop('ClipTest', None, None, 0, 0x1FF, None)
        if not desktop or not set_desktop(desktop):
            raise C.WinError(C.get_last_error())
        clipboard = WinClipboard(images=images)
        yield clipboard
    finally:
        if clipboard:
            clipboard.destroy(clipboard.hwnd)
        if desktop:
            set_desktop(old_desktop)
            close_desktop(desktop)
        set_station(old_station)
        close_station(private_station)


def main():
    with private_clipboard() as clipboard:
        text = '中文\r\n制图\t🚀'
        assert clipboard.open(clipboard.hwnd)
        try:
            assert clipboard.empty()
            assert clipboard.put(clipboard.TEXT, clipboard._memory(text.encode('utf-16-le') + bytes(2)))
        finally:
            clipboard.close()
        assert clipboard.poll() == text
        assert clipboard.poll() is None
        remote = text + ' 被控端'
        watcher = WinClipboard()
        try:
            assert clipboard.apply(remote)
            assert watcher.poll() is None  # independent reader sees the ownership marker
            assert clipboard.open(clipboard.hwnd)
            try:
                assert clipboard.available(clipboard.marker)
                assert clipboard.available(clipboard.no_monitor)
                handle = clipboard.get(clipboard.TEXT)
                ptr = clipboard.lock(handle)
                try:
                    assert C.wstring_at(ptr) == remote
                finally:
                    clipboard.unlock(handle)
            finally:
                clipboard.close()
            assert len(frame(remote)) > len(remote)
        finally:
            watcher.destroy(watcher.hwnd)
    print('WIN32_PRIVATE_CLIPBOARD_PASS unicode/read/write/owner-marker/no-monitor')


if __name__ == '__main__':
    main()
