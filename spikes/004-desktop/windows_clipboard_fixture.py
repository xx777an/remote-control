"""Opt-in xj-f CF_UNICODETEXT fixture. Never reads or backs up the previous clipboard."""
import ctypes as C
from ctypes import wintypes as W
import socket
import sys

SAMPLE = '远控剪贴板测试\n第二行🙂'
CF_UNICODETEXT = 13


def run_once(write, read):
    write(SAMPLE)
    return read().replace('\r\n', '\n') == SAMPLE


def win32_functions():
    user = C.WinDLL('user32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    spec = (
        (user, 'OpenClipboard', W.BOOL, W.HWND), (user, 'EmptyClipboard', W.BOOL),
        (user, 'SetClipboardData', W.HANDLE, W.UINT, W.HANDLE), (user, 'GetClipboardData', W.HANDLE, W.UINT),
        (user, 'CloseClipboard', W.BOOL), (kernel, 'GlobalAlloc', W.HGLOBAL, W.UINT, C.c_size_t),
        (kernel, 'GlobalLock', C.c_void_p, W.HGLOBAL), (kernel, 'GlobalUnlock', W.BOOL, W.HGLOBAL),
        (kernel, 'GlobalFree', W.HGLOBAL, W.HGLOBAL), (kernel, 'GlobalSize', C.c_size_t, W.HGLOBAL),
    )
    for lib, name, result, *args in spec:
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
    return user, kernel


def check(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


def exercise(hwnd):
    user, kernel = win32_functions()
    check(user.OpenClipboard(hwnd))
    installed = None
    size = 0
    try:
        def write(text):
            nonlocal installed, size
            encoded = (text.replace('\n', '\r\n') + '\0').encode('utf-16-le')
            size = len(encoded)
            handle = check(kernel.GlobalAlloc(0x0002, size))
            try:
                ptr = check(kernel.GlobalLock(handle))
                try:
                    C.memmove(ptr, encoded, size)
                finally:
                    kernel.GlobalUnlock(handle)
                check(user.EmptyClipboard())
                installed = check(user.SetClipboardData(CF_UNICODETEXT, handle))
                handle = None  # The clipboard owns the successfully transferred memory.
            finally:
                if handle:
                    kernel.GlobalFree(handle)

        def read():
            handle = check(user.GetClipboardData(CF_UNICODETEXT))
            if handle != installed or kernel.GlobalSize(handle) < size:
                raise RuntimeError('clipboard fixture buffer changed')
            ptr = check(kernel.GlobalLock(handle))
            try:
                return C.string_at(ptr, size).decode('utf-16-le').removesuffix('\0')
            finally:
                kernel.GlobalUnlock(handle)

        return run_once(write, read)
    finally:
        user.CloseClipboard()


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-overwrite-with-fixed-sample']:
        raise SystemExit('xj-f and explicit fixed clipboard overwrite authorization required')
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    try:
        if not exercise(root.winfo_id()):
            raise SystemExit('WINDOWS_CLIPBOARD_FIXTURE_MISMATCH')
        print('WINDOWS_CLIPBOARD_FIXTURE_PASS', flush=True)
    finally:
        root.destroy()
