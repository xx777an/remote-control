"""Read-only Win32 input-desktop probe; no cursor, clipboard, or focus calls.

A positive result is desktop capability only, never permission to inject.
The private negative control creates no window and never calls SwitchDesktop.
"""
import argparse
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import json
import os
from uuid import uuid4


def bind(dll, name, result, *args):
    proc = getattr(dll, name)
    proc.restype, proc.argtypes = result, args
    return proc


u = C.WinDLL('user32', use_last_error=True)
k = C.WinDLL('kernel32', use_last_error=True)
s = C.WinDLL('wtsapi32', use_last_error=True)
station = bind(u, 'GetProcessWindowStation', W.HANDLE)
thread = bind(k, 'GetCurrentThreadId', W.DWORD)
desktop = bind(u, 'GetThreadDesktop', W.HANDLE, W.DWORD)
close_desktop = bind(u, 'CloseDesktop', W.BOOL, W.HANDLE)
get_info = bind(u, 'GetUserObjectInformationW', W.BOOL, W.HANDLE, C.c_int,
                W.LPVOID, W.DWORD, C.POINTER(W.DWORD))


def require(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


def name(obj):
    text = C.create_unicode_buffer(512)
    require(get_info(require(obj), 2, text, C.sizeof(text), None))  # UOI_NAME
    return text.value


def active_wts(session_id):
    query = bind(s, 'WTSQuerySessionInformationW', W.BOOL, W.HANDLE, W.DWORD,
                 C.c_int, C.POINTER(C.c_void_p), C.POINTER(W.DWORD))
    free = bind(s, 'WTSFreeMemory', None, C.c_void_p)
    buffer, length = C.c_void_p(), W.DWORD()
    require(query(None, session_id, 8, C.byref(buffer), C.byref(length)))  # WTSConnectState
    try:
        return bool(buffer and length.value >= 4 and C.cast(buffer, C.POINTER(C.c_int))[0] == 0)
    finally:
        free(buffer)


def inspect():
    session = W.DWORD()
    require(bind(k, 'ProcessIdToSessionId', W.BOOL, W.DWORD, C.POINTER(W.DWORD))(
        os.getpid(), C.byref(session)))
    console = bind(k, 'WTSGetActiveConsoleSessionId', W.DWORD)()
    station_name = name(station())
    desktop_name = name(desktop(thread()))
    query_desktop = bind(u, 'OpenInputDesktop', W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    input_handle = query_desktop(0, False, 1)  # DESKTOP_READOBJECTS
    input_error = C.get_last_error() if not input_handle else 0
    input_name = None
    if input_handle:
        try:
            input_name = name(input_handle)
        finally:
            require(close_desktop(input_handle))
    active_console = session.value not in (0, 0xffffffff) and session.value == console
    return dict(station=station_name, thread_desktop=desktop_name, input_desktop=input_name,
                input_error=input_error, session=session.value, console_session=console,
                interactive_console=(active_console and station_name.casefold() == 'winsta0'
                                     and desktop_name.casefold() == 'default'
                                     and (input_name or '').casefold() == 'default'
                                     and active_wts(session.value)), armed=False)


@contextmanager
def private_control():
    old_station, old_desktop = require(station()), require(desktop(thread()))
    create_station = bind(u, 'CreateWindowStationW', W.HANDLE, W.LPCWSTR, W.DWORD,
                          W.DWORD, W.LPVOID)
    set_station = bind(u, 'SetProcessWindowStation', W.BOOL, W.HANDLE)
    close_station = bind(u, 'CloseWindowStation', W.BOOL, W.HANDLE)
    create_desktop = bind(u, 'CreateDesktopW', W.HANDLE, W.LPCWSTR, W.LPCWSTR,
                          W.LPVOID, W.DWORD, W.DWORD, W.LPVOID)
    set_desktop = bind(u, 'SetThreadDesktop', W.BOOL, W.HANDLE)
    new_station = require(create_station('RTCForeground-' + uuid4().hex, 0, 0xf037f, None))
    new_desktop = None
    try:
        require(set_station(new_station))
        new_desktop = require(create_desktop('Probe', None, None, 0, 0x1ff, None))
        require(set_desktop(new_desktop))
        yield
    finally:
        require(set_station(old_station))
        require(set_desktop(old_desktop))
        if new_desktop:
            require(close_desktop(new_desktop))
        require(close_station(new_station))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-control', action='store_true')
    args = parser.parse_args()
    if args.private_control:
        with private_control():
            result = inspect()
    else:
        result = inspect()
    print(json.dumps(result))


if __name__ == '__main__':
    main()
