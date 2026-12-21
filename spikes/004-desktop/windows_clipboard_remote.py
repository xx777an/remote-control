"""147-side CF_UNICODETEXT write/read using a window owned by that interactive session."""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import socket
import sys


def functions():
    user = C.WinDLL('user32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    for lib, name, result, *args in (
        (user, 'OpenClipboard', W.BOOL, W.HWND), (user, 'EmptyClipboard', W.BOOL),
        (user, 'SetClipboardData', W.HANDLE, W.UINT, W.HANDLE), (user, 'GetClipboardData', W.HANDLE, W.UINT),
        (user, 'CloseClipboard', W.BOOL), (kernel, 'GlobalAlloc', W.HGLOBAL, W.UINT, C.c_size_t),
        (kernel, 'GlobalLock', C.c_void_p, W.HGLOBAL), (kernel, 'GlobalUnlock', W.BOOL, W.HGLOBAL),
        (kernel, 'GlobalFree', W.HGLOBAL, W.HGLOBAL), (kernel, 'GlobalSize', C.c_size_t, W.HGLOBAL),
    ):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
    return user, kernel


def check(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


def transfer(hwnd, text):
    """Write the exact fixture text, then verify the installed buffer and clear it."""
    user, kernel = functions()
    check(user.OpenClipboard(hwnd))
    handle = None
    try:
        encoded = (text.replace('\n', '\r\n') + '\0').encode('utf-16-le')
        handle = check(kernel.GlobalAlloc(0x0002, len(encoded)))
        ptr = check(kernel.GlobalLock(handle))
        try:
            C.memmove(ptr, encoded, len(encoded))
        finally:
            kernel.GlobalUnlock(handle)
        check(user.EmptyClipboard())
        installed = check(user.SetClipboardData(13, handle))
        handle = None
        got = check(user.GetClipboardData(13))
        got_size = kernel.GlobalSize(got)
        if got != installed or got_size < len(encoded):
            raise RuntimeError('clipboard fixture buffer changed')
        ptr = check(kernel.GlobalLock(got))
        try:
            value = C.string_at(ptr, len(encoded)).decode('utf-16-le').removesuffix('\0')
        finally:
            kernel.GlobalUnlock(got)
        if value.replace('\r\n', '\n') != text:
            raise RuntimeError('clipboard fixture text mismatch')
        check(user.EmptyClipboard())
        return hashlib.sha256(value.encode('utf-16-le')).hexdigest(), got_size
    finally:
        if handle:
            kernel.GlobalFree(handle)
        user.CloseClipboard()


if __name__ == '__main__':
    import tkinter as tk
    if socket.gethostname().lower() != '147kf-59':
        raise SystemExit('147 fixture only')
    request = json.loads(sys.stdin.buffer.readline(2048))
    assert set(request) == {'text', 'preflight'}
    root = tk.Tk()
    root.withdraw()
    try:
        if request['preflight']:
            functions()
            print('147_WIN32_CLIPBOARD_APIS_RESOLVED', flush=True)
        else:
            digest, size = transfer(root.winfo_id(), request['text'])
            print(json.dumps({'digest': digest, 'bytes': size}), flush=True)
    finally:
        root.destroy()
