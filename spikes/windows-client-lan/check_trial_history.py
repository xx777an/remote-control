"""Build and run the standalone C# history tests without building the UI."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', required=True, type=Path,
                        help='Existing parent for temporary build/test files')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    csc = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    with tempfile.TemporaryDirectory(prefix='trial-history-', dir=args.scratch) as temp:
        work = Path(temp)
        exe = work / 'TrialHistoryCheck.exe'
        build = subprocess.run([str(csc), '/nologo', '/warnaserror+', '/codepage:65001',
                                '/target:exe', '/main:TrialHistoryCheck', '/out:' + str(exe),
                                'TrialHistory.cs', 'TrialHistoryCheck.cs'], cwd=root)
        if build.returncode:
            return build.returncode
        print('BUILD OK: TrialHistoryCheck.exe (.NET Framework64 csc, warnings as errors)', flush=True)
        check = subprocess.run([str(exe), str(work)], cwd=work, timeout=30)
        if check.returncode:
            return check.returncode
        return subprocess.run([str(exe), str(work), '--reopen'], cwd=work, timeout=30).returncode


if __name__ == '__main__':
    raise SystemExit(main())
