"""Compile the local trial and optionally run the off-screen WinForms check."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
csc = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


def compile_exe(output, main, sources, target='exe', extra=(), use_manifest=True):
    icon = root / 'app.ico'
    icon_flag = ['/win32icon:' + str(icon)] if icon.exists() else []
    manifest = root / 'app.manifest'
    if use_manifest and manifest.exists():
        icon_flag = icon_flag + ['/win32manifest:' + str(manifest)]
    subprocess.run([str(csc), '/nologo', '/warnaserror+', '/codepage:65001',
                    '/target:' + target, '/main:' + main, '/out:' + str(output),
                    '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll',
                    '/r:System.Security.dll', '/r:System.ServiceProcess.dll', '/r:System.Web.Extensions.dll', '/r:System.IO.Compression.dll', '/r:System.IO.Compression.FileSystem.dll', *icon_flag, *extra, *sources], cwd=root, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    # Never take an output path that could overwrite an installed version.
    out = root / 'out'
    out.mkdir(exist_ok=True)
    sources = ['TrialForm.cs', 'TrialProcess.cs', 'TrialStore.cs', 'TrialHistory.cs', 'TrialFirewall.cs', 'TrialAccount.cs', 'ServerConfig.cs']
    if args.check:
        with tempfile.TemporaryDirectory(prefix='ui check ', dir=out) as work:
            work = Path(work)
            viewer = work / 'fixture viewer.exe'
            check = work / 'TrialCheck.exe'
            fixture = work / 'fixture_backend.py'
            fixture.write_bytes((root / fixture.name).read_bytes())
            compile_exe(viewer, 'FixtureViewer', ['FixtureViewer.cs'])
            compile_exe(check, 'TrialCheck', sources + ['TrialCheck.cs'], use_manifest=False)
            subprocess.run([str(check), sys.executable, str(fixture),
                            str(work), str(viewer)], check=True, timeout=45)
    compile_exe(out / 'RemoteClientLanTrial.exe', 'TrialProgram', sources, 'winexe',
                extra=['/define:TRIAL_NUMERIC_DEFAULT'])


if __name__ == '__main__':
    main()
