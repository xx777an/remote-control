"""Build the production panel code against an offscreen viewer and delayed CLOSED receipt."""
import shutil,subprocess,sys,tempfile
from pathlib import Path
from build import compile_exe,root
ui=['TrialForm.cs','TrialProcess.cs','TrialStore.cs','TrialHistory.cs','TrialFirewall.cs']
with tempfile.TemporaryDirectory(dir=root/'out') as td:
    p=Path(td); v=p/'viewer.exe'; c=p/'check.exe'; f=p/'fixture_backend.py'
    shutil.copyfile(root/f.name,f); compile_exe(v,'FixtureViewer',['FixtureViewer.cs']);compile_exe(c,'TrialCheck',ui+['TrialCheck.cs'])
    subprocess.run([str(c),sys.executable,str(f),str(p),str(v),'close-only'],check=True,timeout=25)
