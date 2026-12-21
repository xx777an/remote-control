"""Check candidate viewer audio commands and marker lifetime on a private desktop.

No system capture, keyboard/mouse injection, or user desktop switching.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import nullcontext
from pathlib import Path
import os
import subprocess as sp
import sys
import tempfile
import time
from check_rtc_foreground_desktop import desktop, name, private_control, station, thread


def wait(test, reason, seconds=6):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        result = test()
        if result:
            return result
        time.sleep(.025)
    raise RuntimeError(reason)


def run(viewer, ffmpeg, *, playback=None):
    u = c.WinDLL('user32', use_last_error=True)
    k = c.WinDLL('kernel32', use_last_error=True)
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    u.EnumDesktopWindows.argtypes = (w.HANDLE, callback, w.LPARAM)
    u.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
    u.GetClassNameW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    u.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class Startup(c.Structure):
        _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('desk', w.LPWSTR), ('title', w.LPWSTR),
                    ('position', w.DWORD * 7), ('show', w.WORD), ('reserved2', w.WORD),
                    ('res2', w.LPVOID), ('std', w.HANDLE * 3)]

    class Job(c.Structure):
        _fields_ = [('handle', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]

    k.CreateProcessW.argtypes = (w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR,
                                 c.POINTER(Startup), c.POINTER(Job))
    k.CloseHandle.argtypes = (w.HANDLE,)
    k.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    k.WaitForSingleObject.restype = w.DWORD
    k.TerminateProcess.argtypes = (w.HANDLE, w.UINT)

    def hwnd(process):
        handles = []
        @callback
        def visit(handle, _):
            owner = w.DWORD()
            name = c.create_unicode_buffer(64)
            u.GetWindowThreadProcessId(handle, c.byref(owner))
            if owner.value == process.pid and u.GetClassNameW(handle, name, len(name)) and name.value == 'vpldec-s42':
                handles.append(handle)
            return True
        u.EnumDesktopWindows(desktop(thread()), visit, 0)
        return handles[0] if len(handles) == 1 else None

    def command(h, packet):
        if not u.PostMessageW(h, 0x111, packet, 0):
            raise RuntimeError('owned private window rejected WM_COMMAND')

    with tempfile.TemporaryDirectory(prefix='rtc-native-audio-', dir=os.environ['TMPDIR']) as tmp:
        root = Path(tmp)
        video = root / 'blank.h264'
        sp.run([str(ffmpeg), '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=640x360:r=30',
                '-t', '18', '-c:v', 'libx264', '-g', '30', '-f', 'h264', str(video)], check=True, timeout=12)
        volume = root / 'volume'
        env = dict(os.environ, RTC_AUDIO_CONTROLS=str(volume), RTC_AUDIO_WINDOWS='1')
        for key in ('RTC_DROP_MAILBOX', 'RTC_REVERSE_DRAG_PINNED', 'RTC_REVERSE_DRAG_EXPERIMENTAL'):
            env.pop(key, None)
        exe = [str(viewer), '--annexb', str(video), '--seconds', '38' if playback else '22']
        jobs = []
        with (playback.start(volume) if playback else nullcontext()), private_control():
            try:
                def launch(args):
                    start = Startup()
                    start.cb = c.sizeof(start)
                    start.desk = chr(92).join((name(station()), name(desktop(thread()))))
                    block = c.create_unicode_buffer(chr(0).join(f'{key}={env[key]}' for key in sorted(env, key=str.upper)) + chr(0)*2)
                    proc = Job()
                    cmd = c.create_unicode_buffer(sp.list2cmdline([*exe, *args]))
                    if not k.CreateProcessW(str(viewer), cmd, None, None, False, sp.CREATE_NO_WINDOW | 0x400,
                                            block, str(viewer.parent), c.byref(start), c.byref(proc)):
                        raise c.WinError(c.get_last_error())
                    k.CloseHandle(proc.thread)
                    jobs.append(proc)
                    return proc
                dock = launch([])
                dock_h = wait(lambda: hwnd(dock), 'main viewer not found on private desktop')
                command(dock_h, 0x6b19)
                wait(lambda: volume.is_file() and volume.read_bytes() == b'0 25', 'main volume command failed')
                if playback:
                    playback.check('main')
                child = launch(['--display-output','1','--dock-pid',str(dock.pid)])
                child_h = wait(lambda: hwnd(child), 'second viewer not found on private desktop')
                second = volume.with_name(volume.name + f'.window-{child.pid}')
                marker = second.with_name(second.name + '.live')
                wait(marker.is_file, 'second window did not register its own playback session')
                if playback:
                    playback.check('detached-default')
                for phase, cmd, wanted in (('detached-75', 0x6b4b, b'0 75'), ('detached-mute', 0x6a00, b'1 75'),
                                           ('detached-restore', 0x6a00, b'0 75')):
                    command(child_h, cmd)
                    wait(lambda: second.is_file() and second.read_bytes() == wanted, 'detached command failed')
                    assert volume.read_bytes() == b'0 25', 'detached command changed main volume'
                    if playback:
                        playback.check(phase)
                if not u.PostMessageW(child_h, 0x10, 0, 0):
                    raise RuntimeError('failed to close owned detached viewer')
                wait(lambda: not marker.exists() and not second.exists(), 'detached registration did not retire')
                assert k.WaitForSingleObject(dock.handle, 0) == 258 and volume.read_bytes() == b'0 25'
                if playback:
                    playback.check('main-after-close')
                print('QA_NATIVE_AUDIO_COMMANDS_COEXIST detached=75 main=25 mute_restore=1 close_isolated=1')
            finally:
                for p in jobs[::-1]:
                    if k.WaitForSingleObject(p.handle, 100) == 258:
                        k.TerminateProcess(p.handle, 1)
                        assert k.WaitForSingleObject(p.handle, 4000) == 0
                    k.CloseHandle(p.handle)


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
