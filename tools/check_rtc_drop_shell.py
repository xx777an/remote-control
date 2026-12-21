"""Build and exercise the standalone resolver on the logged-in Windows desktop."""
import asyncio
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess as sp
import tempfile
import time

HERE = Path(__file__).resolve().parent
U = c.WinDLL('user32', use_last_error=True)
U.SetProcessDpiAwarenessContext.argtypes = [c.c_void_p]
U.GetShellWindow.restype = w.HWND
U.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
U.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
U.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
U.WindowFromPoint.argtypes = [w.POINT]
U.WindowFromPoint.restype = w.HWND
U.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
U.MonitorFromPoint.restype = w.HANDLE


class MonitorInfo(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('rcMonitor', w.RECT), ('rcWork', w.RECT), ('dwFlags', w.DWORD)]


U.GetMonitorInfoW.argtypes = [w.HANDLE, c.POINTER(MonitorInfo)]
U.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
U.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                             c.c_int, c.c_int, c.c_int, c.c_int,
                             w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p]
U.CreateWindowExW.restype = w.HWND
U.DestroyWindow.argtypes = [w.HWND]
ENUM = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
U.EnumWindows.argtypes = [ENUM, w.LPARAM]
K = c.WinDLL('kernel32')
K.GetModuleHandleW.argtypes = [w.LPCWSTR]
K.GetModuleHandleW.restype = w.HMODULE


def run(*args, **kwargs):
    return sp.run([str(x) for x in args], capture_output=True, encoding='utf-8',
                  timeout=10, **kwargs)


def text(fn, hwnd):
    buf = c.create_unicode_buffer(1024)
    fn(hwnd, buf, len(buf))
    return buf.value


def fixture_windows(token):
    found = []

    @ENUM
    def visit(hwnd, _):
        if (text(U.GetClassNameW, hwnd) == 'CabinetWClass'
                and token in text(U.GetWindowTextW, hwnd)):
            found.append(hwnd)
        return True

    U.EnumWindows(visit, 0)
    return found


def expect(exe, name, pt, path=None):
    r = run(exe, *pt)
    if path is None:
        assert r.returncode == 1 and not r.stdout, (name, pt, r)
    else:
        assert r.returncode == 0 and r.stdout == str(path) + '\n', (name, pt, r)
    print(f'PASS {name} {pt}', flush=True)


async def copy_to_shell(exe, xy, expected, scratch):
    from input_server import dxgi_output_rect
    from rtc_drop_session import controller_transfer, host_transfer, resolve_on_host

    hits = []
    for output in range(32):
        rect = dxgi_output_rect(output)
        if rect is None:
            continue
        l, t, w, h = rect
        x, y = xy[0] - l, xy[1] - t
        if 0 <= x < w and 0 <= y < h:
            hits.append((output, w, h, x, y))
    assert len(hits) == 1, (xy, hits)
    output, width, height, x, y = hits[0]
    assert await resolve_on_host(exe, (output, width+1, height, x, y)) is None

    done = asyncio.get_running_loop().create_future()

    async def fixture_destination(point):
        observed = await resolve_on_host(exe, point)
        # If a different window arrives on top mid-test, don't write to it.
        return observed if observed == expected else None

    async def host(rd, wr):
        try:
            await host_transfer(rd, wr, fixture_destination, lambda: True)
        except Exception as exc:
            done.set_exception(exc)
        else:
            done.set_result(None)
        finally:
            wr.close()
            await wr.wait_closed()

    src = scratch / ('drop-payload-' + chr(0x6d4b) + '.bin')
    payload = bytes(range(251)) * 3001
    src.write_bytes(payload)
    dest = expected / src.name
    try:
        async with await asyncio.start_server(host, '127.0.0.1', 0) as server, asyncio.timeout(10):
            rd, wr = await asyncio.open_connection(*server.sockets[0].getsockname())
            try:
                assert await controller_transfer(rd, wr, hits[0], (src,))
                await done
            finally:
                wr.close()
                await wr.wait_closed()
        assert dest.read_bytes() == src.read_bytes() == payload
        assert not (expected.parent / src.name).exists()
    finally:
        dest.unlink(missing_ok=True)
        src.unlink(missing_ok=True)
    print(f'PASS actual Shell destination mapped from DXGI output {output}; byte-exact copy {len(payload)}', flush=True)
    return hits[0]


def main(resolver=None, session_check=None):
    assert U.SetProcessDpiAwarenessContext(-4) and U.GetShellWindow(), 'Run in the interactive Windows desktop'
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    clang = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
    with tempfile.TemporaryDirectory(prefix='rtc-drop-shell-', dir=scratch) as tmp:
        tmp = Path(tmp)
        exe, locator = resolver or (tmp / 'resolve.exe'), tmp / 'points.exe'
        builds = [('check_rtc_drop_shell_points.cpp', locator)]
        if resolver is None:
            builds.append(('rtc_drop_shell.cpp', exe))
        def build(source, binary, *flags):
            sp.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
                    '-Wall', '-Wextra', '-Werror', '-municode', '-static', *flags, str(HERE / source),
                    '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi',
                    '-o', str(binary)], check=True, timeout=60)
        for source, binary in builds:
            build(source, binary)
        expect(exe, 'off monitor', (-2147483648, 0))
        bad = run(exe, '1junk', 0)
        assert bad.returncode == 2 and not bad.stdout, bad
        print('PASS malformed coordinates', flush=True)
        desk = run(locator, 'desktop', check=True).stdout.strip().splitlines()
        desktop_path = Path(desk[0])
        desktop_blank = tuple(map(int, desk[1].split()))
        displayed = U.MonitorFromPoint(w.POINT(*desktop_blank), 0)
        monitor = MonitorInfo(cbSize=c.sizeof(MonitorInfo))
        assert displayed and U.GetMonitorInfoW(displayed, c.byref(monitor)), 'desktop oracle point must be on an attached display'
        desktop_error = None
        try:
            expect(exe, 'stock desktop background', desktop_blank, desktop_path)
        except AssertionError as exc:
            # Still diagnose the independent Explorer fixture. The overall
            # check must remain failed if the bare desktop was not resolved.
            desktop_error = exc
            print('FAIL stock desktop background resolution', desktop_blank, flush=True)
            tracer = tmp / 'resolve-trace.exe'
            build('rtc_drop_shell.cpp', tracer, '-DS72_TRACE')
            probe = run(tracer, *desktop_blank)
            print('DESKTOP_TRACE', probe.returncode, probe.stderr.strip(), flush=True)
        if len(desk) == 3:
            expect(exe, 'stock desktop icon', tuple(map(int, desk[2].split())))
        else:
            print('SKIP desktop icon: none exposed', flush=True)
        root = tmp / ('target-' + tmp.name)
        root.mkdir()
        child = root / 'Child-\u6d4b\u8bd5'
        child.mkdir()
        file = root / 'File.txt'
        file.write_bytes(b'fixture only')
        junction = root / 'Junction'
        sp.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(child)],
               check=True, capture_output=True, timeout=10)
        assert not fixture_windows(root.name)
        try:
            sp.Popen([str(Path(os.environ['WINDIR']) / 'explorer.exe'), '/n,', str(root)])
            deadline = time.monotonic() + 12
            placed = None
            while time.monotonic() < deadline:
                wins = fixture_windows(root.name)
                if len(wins) == 1:
                    if placed != wins[0]:
                        # Place only our Explorer window on the display with a proven
                        # exposed Desktop point. No activation and no changes to other windows.
                        work = monitor.rcWork
                        width, height = min(860, work.right - work.left), min(580, work.bottom - work.top)
                        assert U.SetWindowPos(wins[0], -1, work.left, work.top, width, height, 0x10), c.get_last_error()
                        placed = wins[0]
                    points = run(locator, 'explorer', wins[0])
                    if points.returncode == 0:
                        break
                time.sleep(.2)
            else:
                raise AssertionError(('fixture Explorer not ready', wins, locals().get('points')))
            pts = {name: (int(x), int(y)) for name, x, y in
                   (line.split() for line in points.stdout.splitlines())}
            assert set(pts) == {'blank', 'child', 'file', 'junction', 'chrome'}, points
            expect(exe, 'stock Explorer blank', pts['blank'], root)
            expect(exe, 'stock Explorer child directory', pts['child'], child)
            expect(exe, 'stock Explorer file', pts['file'])
            expect(exe, 'stock Explorer junction', pts['junction'])
            expect(exe, 'stock Explorer chrome', pts['chrome'])
            for name, point in [('Explorer', pts['blank']), ('desktop', desktop_blank)]:
                # A tiny nonactivating own window; no cursor or input injection.
                x, y = point
                cover = U.CreateWindowExW(0x08000088, 'Button', 'S7.2 fixture cover', 0x90000000,
                                          x-10, y-10, 21, 21, None, None,
                                          K.GetModuleHandleW(None), None)
                assert cover, c.get_last_error()
                try:
                    assert U.SetWindowPos(cover, -1, 0, 0, 0, 0, 0x53), c.get_last_error()
                    actual = U.WindowFromPoint(w.POINT(x, y))
                    assert actual == cover, ('cover not on top', cover, actual)
                    expect(exe, name + ' covered by non-Shell window', point)
                finally:
                    U.DestroyWindow(cover)
            geometry = asyncio.run(copy_to_shell(exe, pts['child'], child, tmp))
            if session_check is not None:
                asyncio.run(session_check(geometry, child, tmp))
        finally:
            # Only close windows created for our unique fixture path.
            for hwnd in fixture_windows(root.name):
                U.PostMessageW(hwnd, 0x10, 0, 0)
            deadline = time.monotonic() + 5
            while fixture_windows(root.name) and time.monotonic() < deadline:
                time.sleep(.1)
            assert not fixture_windows(root.name), 'fixture Explorer did not close'
            junction.rmdir()
        assert set(root.iterdir()) == {child, file}
        assert not list(child.iterdir()) and file.read_bytes() == b'fixture only'
        print('RTC_DROP_EXPLORER_PASS fixture unchanged; fixture windows closed', flush=True)
        if desktop_error is not None:
            raise desktop_error
        print('RTC_DROP_SHELL_PASS fixture unchanged; fixture windows closed', flush=True)


if __name__ == '__main__':
    main()
