"""Build and run only the isolated Win32 overlay fixture on Windows."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=Path(os.environ['ProgramFiles']) /
                        'Windhawk/Compiler/bin/clang++.exe')
    parser.add_argument('--baseline', action='store_true', help='disable paint and receipt to verify the assertions')
    parser.add_argument('--bmp', type=Path, help='save the replacement overlay WM_PAINT bitmap')
    args = parser.parse_args()
    scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).with_name('overlay_fixture.cpp')
    with tempfile.TemporaryDirectory(prefix='rtc-drop-overlay-', dir=scratch) as temp:
        exe = Path(temp) / 'overlay_fixture.exe'
        for name in ('AAAA', 'ZZZZ'):
            (Path(temp) / name).mkdir()
        command = [str(args.compiler), '-target', 'x86_64-w64-mingw32', '-std=c++20',
                   '-fuse-ld=lld', '-Wall', '-Wextra', '-Werror', '-static', '-municode']
        if args.baseline:
            command.append('-DOVERLAY_BASELINE')
        subprocess.run([*command, str(source), '-luser32', '-lgdi32', '-o', str(exe)],
                       timeout=60, check=True)
        artifact = str(args.bmp.resolve()) if args.bmp else ''
        return subprocess.run([str(exe), temp, artifact], timeout=15, check=False).returncode


if __name__ == '__main__':
    raise SystemExit(main())
