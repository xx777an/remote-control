"""Test the 147 capture backend in its logged-in session; no frames are saved."""
from pathlib import Path
import re
import secrets
import sys
import tempfile

from stage_pair_trial import ps, upload


def main():
    encoder = Path(sys.argv[1]).resolve()
    if not encoder.is_file():
        raise FileNotFoundError(encoder)
    root = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rtc-gpu-' + secrets.token_hex(6)
    task = 'Hermes-Rtc-' + root.rsplit('/', 1)[-1]
    ps(f"New-Item -ItemType Directory -Force '{root}' | Out-Null", remote=True)
    try:
        upload([encoder, *sorted(encoder.parent.glob('*.dll'))], root)
        script = f"""
$ErrorActionPreference='Continue'
Set-Location '{root}'
$env:RTC_TRIAL_NVENC='1'
$env:Path=(Get-Location).Path+';'+$env:Path
& '.\\{encoder.name}' --threaded --capture-wgc --seconds 4 --fps 30 --output 0 --kbps 8000 --out s32:pipe 2> $null | Set-Content native.txt
$LASTEXITCODE | Set-Content done.txt
"""
        with tempfile.TemporaryDirectory() as d:
            check = Path(d) / 'check.ps1'
            check.write_text(script, encoding='ascii')
            upload([check], root)
        output = ps(f"$ProgressPreference='SilentlyContinue'; $u=(Get-CimInstance Win32_ComputerSystem).UserName; if (!$u) {{throw 'console user missing'}}; "
                    f"$a=New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File {root}/check.ps1'; "
                    "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Highest; "
                    "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 24); "
                    f"Register-ScheduledTask -TaskName '{task}' -Action $a -Principal $p -Settings $s | Out-Null; "
                    f"Start-ScheduledTask -TaskName '{task}'; $until=[DateTime]::UtcNow.AddSeconds(22); "
                    f"while (!(Test-Path '{root}/done.txt') -and [DateTime]::UtcNow -lt $until) {{Start-Sleep -Milliseconds 250}}; "
                    f"if (!(Test-Path '{root}/done.txt')) {{throw 'no test result from console'}}; "
                    f"'NATIVE_RC='+(Get-Content '{root}/done.txt'); "
                    f"Get-Content '{root}/native.txt' -ErrorAction SilentlyContinue", remote=True)
        print(output, flush=True)
    finally:
        print(ps(f"$ProgressPreference='SilentlyContinue'; $t=Get-ScheduledTask -TaskName '{task}' -ErrorAction SilentlyContinue; "
                 f"if ($t) {{if ($t.State -eq 'Running') {{Stop-ScheduledTask -TaskName '{task}'}}; Unregister-ScheduledTask -TaskName '{task}' -Confirm:$false}}; "
                 f"Remove-Item '{root}' -Recurse -Force; if(Test-Path '{root}') {{throw 'cleanup failed'}}; 'CLEAN'", remote=True))
    if not (re.search(r'(?m)^NATIVE_RC=0\s*$', output) and re.search(r'(?m)^NVENC_RESULT encoded=[1-9][0-9]*\s*$', output)):
        raise SystemExit('native desktop NVENC path did not encode')


if __name__ == '__main__':
    main()
