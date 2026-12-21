"""Exercise --source against a uniquely named, real Explorer fixture (Windows, pywin32)."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess as sp
import tempfile
import time

from win32com.client import Dispatch

from check_rtc_drop_shell import HERE, K, U, fixture_windows, run


def expect(exe, label, point, paths=(), code=1):
    result = run(exe, '--source', *point)
    expected = ''.join(f'{p}\n' for p in sorted(paths))
    assert (result.returncode, result.stdout) == (code, expected), (label, result, expected)
    print('PASS', label, flush=True)


def fixture_view(hwnd, folder):
    # Only ever change the selection in our own fixture. No injected input.
    for window in Dispatch('Shell.Application').Windows():
        if window.HWND == hwnd and Path(window.Document.Folder.Self.Path) == folder:
            return window.Document
    raise AssertionError('could not bind fixture for selection')


def selected(view):
    # Item.Name can hide extensions; compare actual fixture paths instead.
    return {Path(item.Path).name for item in view.SelectedItems()}


def select(view, *names):
    for i, name in enumerate(names):
        item = view.Folder.ParseName(name)
        assert item is not None, name
        view.SelectItem(item, 1 | (4 if i == 0 else 0))  # SELECT, DESELECTOTHERS
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if selected(view) == set(names):
            return
        time.sleep(.05)
    assert selected(view) == set(names)


def main():
    assert U.SetProcessDpiAwarenessContext(-4) and U.GetShellWindow(), 'Interactive desktop required'
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    clang = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
    with tempfile.TemporaryDirectory(prefix='rtc-reverse-shell-', dir=scratch) as tmp:
        tmp = Path(tmp)
        exe, locator = tmp / 'resolve.exe', tmp / 'points.exe'
        for source, binary in [('rtc_drop_shell.cpp', exe), ('check_rtc_drop_shell_points.cpp', locator)]:
            sp.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-fuse-ld=lld',
                    '-Wall', '-Wextra', '-Werror', '-municode', '-static', str(HERE / source),
                    '-lole32', '-loleaut32', '-loleacc', '-lshell32', '-luuid', '-ldwmapi',
                    '-o', str(binary)], check=True, timeout=60)
        expect(exe, 'invalid coordinate', ('1junk', 0), code=2)
        expect(exe, 'off monitor', (-2147483648, 0))
        root = tmp / ('reverse-fixture-' + tmp.name)
        root.mkdir()
        file = root / 'File.txt'
        other = root / 'Child-\u6d4b\u8bd5 with spaces.txt'
        file.write_bytes(b'first')
        other.write_bytes(b'second')
        directory = root / 'Directory'
        directory.mkdir()
        shortcut = root / 'Shortcut.lnk'
        link = Dispatch('WScript.Shell').CreateShortcut(str(shortcut))
        link.TargetPath = str(file)
        link.Save()
        junction = root / 'Junction'
        sp.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(directory)],
               check=True, capture_output=True, timeout=10)
        assert not fixture_windows(root.name)
        try:
            sp.Popen([str(Path(os.environ['WINDIR']) / 'explorer.exe'), '/n,', str(root)])
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                wins = fixture_windows(root.name)
                if len(wins) == 1:
                    points = run(locator, 'explorer', wins[0])
                    if points.returncode == 0:
                        break
                time.sleep(.2)
            else:
                raise AssertionError(('fixture Explorer not ready', wins, locals().get('points')))
            pts = {name: (int(x), int(y)) for name, x, y in
                   (line.split() for line in points.stdout.splitlines())}
            assert set(pts) == {'blank', 'child', 'file', 'junction', 'chrome'}, points
            expect(exe, 'exact Explorer file', pts['file'], (file,), code=0)
            expect(exe, 'Unicode path with spaces', pts['child'], (other,), code=0)
            for target in ('blank', 'chrome', 'junction'):
                expect(exe, 'reject Explorer ' + target, pts[target])
            view = fixture_view(wins[0], root)
            select(view, file.name, other.name)
            expect(exe, 'selected hit returns both files', pts['file'], (file, other), code=0)
            expect(exe, 'other selected hit returns same files', pts['child'], (file, other), code=0)
            assert selected(view) == {file.name, other.name}
            select(view, other.name, directory.name)
            expect(exe, 'unselected hit ignores unrelated selection', pts['file'], (file,), code=0)
            expect(exe, 'mixed file and directory selection rejects entirely', pts['child'])
            assert selected(view) == {other.name, directory.name}
            select(view, file.name, shortcut.name)
            expect(exe, 'mixed file and shortcut selection rejects entirely', pts['file'])
            assert selected(view) == {file.name, shortcut.name}
            x, y = pts['file']
            cover = U.CreateWindowExW(0x08000088, 'Button', 'Reverse fixture cover', 0x90000000,
                                      x-10, y-10, 21, 21, None, None, K.GetModuleHandleW(None), None)
            assert cover, c.get_last_error()
            try:
                assert U.SetWindowPos(cover, -1, 0, 0, 0, 0, 0x53), c.get_last_error()
                assert U.WindowFromPoint(w.POINT(x, y)) == cover
                expect(exe, 'covered file rejects', pts['file'])
            finally:
                U.DestroyWindow(cover)
            assert file.read_bytes() == b'first' and other.read_bytes() == b'second'
        finally:
            for hwnd in fixture_windows(root.name):
                U.PostMessageW(hwnd, 0x10, 0, 0)
            deadline = time.monotonic() + 5
            while fixture_windows(root.name) and time.monotonic() < deadline:
                time.sleep(.1)
            assert not fixture_windows(root.name), 'fixture Explorer did not close'
            junction.rmdir()
        assert set(root.iterdir()) == {file, other, directory, shortcut} and not list(directory.iterdir())
        print('RTC_REVERSE_SHELL_PASS fixture unchanged; fixture window closed')


if __name__ == '__main__':
    main()
