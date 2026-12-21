"""Rebuild only the trial EXE (nine-digit default) and swap it into the tested bundle."""
import shutil
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build import compile_exe  # noqa: E402

SOURCE = HERE / 'out/RemoteClientLanTrial-S9.1-nine-digit-clipboard-teardown-internal-qa.zip'
TARGET = HERE / 'out/RemoteClientLanTrial-S9.1-nine-digit-firewall3-internal-qa.zip'
MEMBER = 'RemoteClientLanTrial/RemoteClientLanTrial.exe'
UI = ['TrialForm.cs', 'TrialProcess.cs', 'TrialStore.cs', 'TrialHistory.cs', 'TrialFirewall.cs']

exe = HERE / 'out/RemoteClientLanTrial-numeric.exe'
compile_exe(exe, 'TrialProgram', UI + ['/define:TRIAL_NUMERIC_DEFAULT'], 'winexe')
payload = exe.read_bytes()
print('exe bytes', len(payload), flush=True)

if TARGET.exists():
    TARGET.unlink()
with zipfile.ZipFile(SOURCE) as src, zipfile.ZipFile(TARGET, 'x', zipfile.ZIP_DEFLATED, compresslevel=3) as dst:
    for item in src.infolist():
        body = payload if item.filename == MEMBER else src.read(item.filename)
        dst.writestr(item, body)
with zipfile.ZipFile(TARGET) as check:
    assert check.testzip() is None
    import hashlib
    same = sum(1 for n in check.namelist() if n != MEMBER and
               hashlib.sha256(check.read(n)).digest() == hashlib.sha256(zipfile.ZipFile(SOURCE).read(n)).digest())
    print('members', len(check.namelist()), 'identical_except_exe', same, flush=True)
print('TARGET', TARGET, hashlib.sha256(TARGET.read_bytes()).hexdigest())
