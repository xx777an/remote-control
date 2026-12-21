"""Local read-only desktop-boundary probe; never switches desktop or sends input."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import datetime as dt
import os
import time

u = c.WinDLL('user32', use_last_error=True)
k = c.WinDLL('kernel32', use_last_error=True)
u.OpenInputDesktop.argtypes = (w.DWORD, w.BOOL, w.DWORD)
u.OpenInputDesktop.restype = w.HANDLE
u.GetUserObjectInformationW.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD))
u.GetUserObjectInformationW.restype = w.BOOL
u.CloseDesktop.argtypes = (w.HANDLE,)
u.CloseDesktop.restype = w.BOOL
k.ProcessIdToSessionId.argtypes = (w.DWORD, c.POINTER(w.DWORD))
k.ProcessIdToSessionId.restype = w.BOOL


def observe():
    # Request read-object access only; never attach to another desktop.
    h = u.OpenInputDesktop(0, False, 1)
    if not h:
        return 'inaccessible', c.get_last_error()
    try:
        name, size = c.create_unicode_buffer(128), w.DWORD()
        if not u.GetUserObjectInformationW(h, 2, name, c.sizeof(name), c.byref(size)):
            return 'name-unavailable', c.get_last_error()
        return ('Default' if name.value.casefold() == 'default' else 'non-default'), 0
    finally:
        u.CloseDesktop(h)


def emit(*parts):
    print(dt.datetime.now().astimezone().isoformat(timespec='milliseconds'), *parts, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, default=0, choices=(0, 150))
    args = parser.parse_args()
    sid = w.DWORD()
    if not k.ProcessIdToSessionId(os.getpid(), c.byref(sid)) or not sid.value:
        emit('ABORT non-interactive process')
        return 1
    first = observe()
    if first != ('Default', 0):
        emit('ABORT baseline not Default', *first, 'session', sid.value)
        return 1
    if args.seconds == 0:
        emit('PASS baseline', *first, 'session', sid.value)
        return 0
    emit('LOCK_PROBE_READY', 'session', sid.value, 'window_seconds', args.seconds)
    end = time.monotonic() + args.seconds
    last = first
    episode = False
    while time.monotonic() < end:
        state = observe()
        if state != last:
            emit('DESKTOP', *state)
            if state[0] != 'Default':
                episode = True
            elif episode:
                emit('PASS desktop boundary and return observed; correlate with local lock/unlock')
                return 0
            last = state
        time.sleep(.25)
    emit('TIMEOUT no complete boundary and return')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
