"""Build and run the isolated Windows Shell release-binding spike."""
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    source = Path(__file__).with_name('probe.cpp')
    clang = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler/bin/clang++.exe'
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    with tempfile.TemporaryDirectory(prefix='rtc-exact-release-', dir=scratch) as work:
        root = Path(work)
        for name in ('A', 'B'):
            (root / name / 'Child').mkdir(parents=True)
            (root / name / 'File.txt').write_bytes(name.encode('ascii'))
        (root / 'replacement').mkdir()
        exe = root / 'probe.exe'
        subprocess.run([str(clang), '-target', 'x86_64-w64-mingw32', '-std=c++20',
                        '-D_WIN32_WINNT=0x0A00', '-fuse-ld=lld', '-Wall', '-Wextra', '-municode', '-static',
                        str(source), '-lole32', '-lshell32', '-luuid', '-loleaut32',
                        '-loleacc', '-o', str(exe)], check=True, timeout=60)
        subprocess.run([str(exe), str(root)], check=True, timeout=35)
        for name in ('A', 'B'):
            assert sorted(p.name for p in (root / name).iterdir()) == ['Child', 'File.txt']
            assert (root / name / 'File.txt').read_bytes() == name.encode('ascii')
            assert not list((root / name / 'Child').iterdir())
        assert not list((root / 'replacement').iterdir()) and not (root / 'original').exists()


if __name__ == '__main__':
    main()
