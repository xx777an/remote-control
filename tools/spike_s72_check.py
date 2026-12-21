"""Build/run the non-deployable S7.2 fixture; only scratch files are touched."""
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    source = Path(__file__).with_name('spike_s72_hit.cpp')
    clang = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Windhawk/Compiler/bin/clang++.exe'
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='s72-', dir=scratch) as tmp:
        exe = Path(tmp) / 'probe.exe'
        root = Path(tmp) / 'fixture'
        root.mkdir()
        (root / 'Child').mkdir()
        (root / 'File.txt').write_bytes(b'not a drop payload')
        subprocess.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20',
                        '-fuse-ld=lld', '-Wall', '-Wextra', '-municode', '-static',
                        str(source), '-lole32', '-lshell32', '-luuid',
                        '-loleaut32', '-loleacc', '-o', str(exe)], check=True, timeout=60)
        result = subprocess.run([str(exe), str(root)], capture_output=True, text=True,
                                errors='replace', timeout=25)
        print(result.stdout, end='')
        print(result.stderr, end='')
        result.check_returncode()
        expect = {'geometry': 'pass', 'folder-item': 'Child', 'file-item': 'reject',
                  'view-blank': 'fixture', 'covered': 'reject', 'outside': 'reject',
                  'desktop-known-folder': 'pass', 'reparse': 'reject'}
        cases = [line.removeprefix('CASE ').split('=', 1)
                 for line in result.stdout.splitlines() if line.startswith('CASE ')]
        actual = dict(cases)
        assert len(cases) == len(actual) and actual == expect, (expect, cases)
        assert sorted(p.name for p in root.iterdir()) == ['Child', 'File.txt']
        assert (root / 'File.txt').read_bytes() == b'not a drop payload'
        assert not list((root / 'Child').iterdir())
        print(f'S72_PRIVATE_SHELL_PASS cases={len(actual)} fixture unchanged')


if __name__ == '__main__':
    main()
