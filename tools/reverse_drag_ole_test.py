"""Build and run the isolated Windows reverse-drag OLE fixture."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from check_clipboard_win32 import private_clipboard


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--child':
        with private_clipboard():
            test = ctypes.WinDLL(sys.argv[2]).reverse_drag_ole_test
            test.argtypes, test.restype = (ctypes.c_wchar_p,), None
            test(str(Path(sys.argv[2]).with_name('target')))
        return
    source = Path(__file__).with_name('reverse_drag_ole_test.cpp').resolve()
    compiler = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='reverse-drag-', dir=scratch) as temp:
        library = Path(temp) / 'reverse_drag_ole_test.dll'
        subprocess.run([os.environ.get('CXX', str(compiler)), '-target', 'x86_64-w64-mingw32',
                        '-std=c++20', '-Wall', '-Wextra', '-Werror', '-O2', '-static',
                        '-fuse-ld=lld', '-shared', str(source), '-o', str(library),
                        '-lole32', '-lshell32', '-luuid', '-luser32'], check=True, timeout=60)
        target = Path(temp) / 'target'
        target.mkdir()
        subprocess.run([sys._base_executable, '-B', __file__, '--child', str(library)], check=True, timeout=20)
        assert {p.name for p in target.iterdir()} == {'\u6587\u4ef6.txt', 'empty.txt'}
        expected_size = 2 * 262144 + 7
        assert (target / '\u6587\u4ef6.txt').read_bytes() == (bytes(range(251)) * (expected_size // 251 + 1))[:expected_size]
        assert (target / 'empty.txt').read_bytes() == b''
        print('REVERSE_DRAG_SHELL_BYTES_PASS')


if __name__ == '__main__':
    main()
