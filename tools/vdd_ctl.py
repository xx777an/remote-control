"""Minimal Parsec VDD controller (ctypes) - add/remove virtual displays.

Talks to the already-installed "Parsec Virtual Display Adapter" through its device
interface GUID, using the same IOCTLs as nomi-san/parsec-vdd (app/Vdd/Core.cs).

    python vdd_ctl.py version
    python vdd_ctl.py add
    python vdd_ctl.py remove 0
"""
import ctypes as c
from ctypes import wintypes as w
import subprocess
import sys
import time

GUID_STR = '{00b41627-04c4-429e-a26e-0265cf50c8fa}'
DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000

IOCTL_ADD = 0x22E004
IOCTL_REMOVE = 0x22A008
IOCTL_UPDATE = 0x22A00C
IOCTL_VERSION = 0x22E010

setupapi = c.WinDLL('setupapi', use_last_error=True)
kernel32 = c.WinDLL('kernel32', use_last_error=True)


class GUID(c.Structure):
    _fields_ = [('Data1', w.DWORD), ('Data2', w.WORD), ('Data3', w.WORD),
                ('Data4', c.c_ubyte * 8)]


class SP_DEVICE_INTERFACE_DATA(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('InterfaceClassGuid', GUID),
                ('Flags', w.DWORD), ('Reserved', c.POINTER(w.DWORD))]


class OVERLAPPED(c.Structure):
    _fields_ = [('Internal', c.POINTER(w.DWORD)), ('InternalHigh', c.POINTER(w.DWORD)),
                ('Offset', w.DWORD), ('OffsetHigh', w.DWORD), ('hEvent', w.HANDLE)]


PVOID = c.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [c.POINTER(GUID), w.LPCWSTR, w.HWND, w.DWORD]
setupapi.SetupDiGetClassDevsW.restype = w.HANDLE
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [w.HANDLE, PVOID, c.POINTER(GUID), w.DWORD,
                                                c.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiEnumDeviceInterfaces.restype = w.BOOL
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [w.HANDLE,
                                                      c.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                      PVOID, w.DWORD, c.POINTER(w.DWORD), PVOID]
setupapi.SetupDiGetDeviceInterfaceDetailW.restype = w.BOOL
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [w.HANDLE]
setupapi.SetupDiDestroyDeviceInfoList.restype = w.BOOL
kernel32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, PVOID, w.DWORD, w.DWORD, w.HANDLE]
kernel32.CreateFileW.restype = w.HANDLE
kernel32.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, PVOID, w.DWORD, PVOID, w.DWORD,
                                     c.POINTER(w.DWORD), c.POINTER(OVERLAPPED)]
kernel32.DeviceIoControl.restype = w.BOOL
kernel32.CreateEventW.argtypes = [PVOID, w.BOOL, w.BOOL, w.LPCWSTR]
kernel32.CreateEventW.restype = w.HANDLE
kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
kernel32.WaitForSingleObject.restype = w.DWORD
kernel32.GetOverlappedResult.argtypes = [w.HANDLE, c.POINTER(OVERLAPPED),
                                         c.POINTER(w.DWORD), w.BOOL]
kernel32.GetOverlappedResult.restype = w.BOOL
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CloseHandle.restype = w.BOOL


def extend_desktop():
    """Make the newly attached VDD an extended display instead of Windows' default clone."""
    try:
        fn = c.windll.user32.SetDisplayConfig
        fn.argtypes = [w.UINT, c.c_void_p, w.UINT, c.c_void_p, w.UINT]
        fn.restype = w.LONG
        rc = fn(0, None, 0, None, 0x84)   # SDC_TOPOLOGY_EXTEND | SDC_APPLY
        if rc == 0:
            return True
    except Exception:
        pass
    try:
        subprocess.run(['DisplaySwitch.exe', '/extend'], timeout=4,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return True
    except Exception:
        return False


def parse_guid(text):
    g = GUID()
    if c.windll.ole32.CLSIDFromString(c.c_wchar_p(text), c.byref(g)) != 0:
        raise ValueError('bad guid ' + text)
    return g


def device_paths():
    guid = parse_guid(GUID_STR)
    flags = DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    info = setupapi.SetupDiGetClassDevsW(c.byref(guid), None, None, flags)
    if info in (None, 0) or info == w.HANDLE(-1).value:
        raise OSError('SetupDiGetClassDevs failed %d' % c.get_last_error())
    paths = []
    index = 0
    while True:
        did = SP_DEVICE_INTERFACE_DATA()
        did.cbSize = c.sizeof(did)
        if not setupapi.SetupDiEnumDeviceInterfaces(info, None, c.byref(guid), index,
                                                    c.byref(did)):
            break
        size = w.DWORD()
        setupapi.SetupDiGetDeviceInterfaceDetailW(info, c.byref(did), None, 0,
                                                 c.byref(size), None)
        buf = c.create_string_buffer(size.value)
        c.cast(buf, c.POINTER(w.DWORD))[0] = 8 if c.sizeof(c.c_void_p) == 8 else 6
        if setupapi.SetupDiGetDeviceInterfaceDetailW(info, c.byref(did), buf, size.value,
                                                    None, None):
            paths.append(c.wstring_at(c.addressof(buf) + 4))
        index += 1
    setupapi.SetupDiDestroyDeviceInfoList(info)
    return paths


def open_device():
    for path in device_paths():
        handle = kernel32.CreateFileW(c.c_wchar_p(path), GENERIC_READ | GENERIC_WRITE,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                                      OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if handle not in (0, w.HANDLE(-1).value):
            return handle, path
    raise OSError('cannot open Parsec VDD device (paths=%r, err=%d)'
                  % (device_paths(), c.get_last_error()))


def ioctl(handle, code, payload=b'', result_size=4, timeout=5000, debug=False):
    """Issue one overlapped IOCTL and poll its result (same semantics as Core.cs)."""
    inbuf = c.create_string_buffer(32)
    for position, byte in enumerate(payload[:32]):
        inbuf[position] = bytes([byte])


    outbuf = c.create_string_buffer(max(result_size, 1))
    ov = OVERLAPPED()
    ov.hEvent = kernel32.CreateEventW(None, False, False, None)
    if not ov.hEvent:
        return False, None
    try:
        c.set_last_error(0)
        ok = kernel32.DeviceIoControl(handle, c.c_uint32(code), inbuf, 32, outbuf,
                                      result_size, None, c.byref(ov))
        call_err = c.get_last_error()
        c.set_last_error(0)
        wait = kernel32.WaitForSingleObject(ov.hEvent, timeout)
        transferred = w.DWORD()
        done = kernel32.GetOverlappedResult(handle, c.byref(ov), c.byref(transferred), False)
        result_err = c.get_last_error()
        if debug:
            print('  ioctl 0x%X call=%s err=%d wait=0x%X done=%s err=%d moved=%d'
                  % (code, bool(ok), call_err, wait, bool(done), result_err, transferred.value))
        value = c.c_int32.from_buffer_copy(outbuf.raw[:4]).value if result_size else None
        return bool(done), value
    finally:
        kernel32.CloseHandle(ov.hEvent)


def keep_session():
    """Hold one VDD device handle open and answer add/remove on stdin while sending the
    periodic IOCTL_UPDATE heartbeat the driver needs (otherwise displays unplug after ~1s)."""
    import queue
    import threading
    handle, path = open_device()
    ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
    cmds = queue.Queue()

    def reader():
        for line in sys.stdin:
            cmds.put(line.strip())
        cmds.put(None)

    threading.Thread(target=reader, daemon=True).start()
    print('READY', flush=True)
    last_update = 0.0
    try:
        while True:
            now = time.monotonic()
            if now - last_update >= 0.4:
                ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                last_update = now
            try:
                line = cmds.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                break
            parts = line.split()
            if not parts:
                continue
            if parts[0] == 'add':
                ok, value = ioctl(handle, IOCTL_ADD, b'', 4, 8000, debug=True)
                if ok:
                    ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                    time.sleep(0.25)
                    ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                    time.sleep(0.25)
                    extended = extend_desktop()
                    print('extend topology ok=%s' % extended, flush=True)
                    time.sleep(0.5)
                    ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                print('RESULT add %d %s' % (1 if ok else 0, value if value is not None else -1), flush=True)
            elif parts[0] == 'remove':
                index = int(parts[1]) if len(parts) > 1 else 0
                ok, _ = ioctl(handle, IOCTL_REMOVE, bytes([0, index & 0xFF]), 0, 4000)
                if ok:
                    ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                print('RESULT remove %d %d' % (1 if ok else 0, index), flush=True)
            elif parts[0] == 'quit':
                break
    finally:
        kernel32.CloseHandle(handle)


def main(argv):
    if not argv:
        raise SystemExit('usage: vdd_ctl.py version|add|remove <index>|list|keep')
    if argv[0] == 'keep':
        keep_session()
        return
    handle, path = open_device()
    try:
        cmd = argv[0]
        if cmd == 'version':
            ok, value = ioctl(handle, IOCTL_VERSION, b'', 4, 100, debug=True)
            if ok:
                print('driver %d.%d' % ((value >> 16) & 0xFFFF, value & 0xFFFF))
            else:
                print('VERSION ioctl failed')
        elif cmd == 'add':
            ok, value = ioctl(handle, IOCTL_ADD, b'', 4, 8000, debug=True)
            print('add ok=%s index=%s' % (ok, value))
            if ok:
                ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                time.sleep(0.3)
                extend_desktop()
                time.sleep(0.5)
                ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
        elif cmd == 'remove':
            index = int(argv[1]) if len(argv) > 1 else 0
            ok, _ = ioctl(handle, IOCTL_REMOVE, bytes([0, index & 0xFF]), 0, 4000)
            print('remove ok=%s index=%d' % (ok, index))
            if ok:
                ioctl(handle, IOCTL_UPDATE, b'', 0, 1000)
                time.sleep(1)
        elif cmd == 'list':
            print('\n'.join(device_paths()))
        else:
            raise SystemExit('unknown command ' + cmd)
    finally:
        kernel32.CloseHandle(handle)


if __name__ == '__main__':
    main(sys.argv[1:])
