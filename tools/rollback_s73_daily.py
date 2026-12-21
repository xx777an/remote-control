"""Roll the daily entry back from S7.3 (rtc_v33) to the S7.2 bundle (rtc_v32-era launcher)."""
import base64
import subprocess as sp
import sys
from pathlib import Path

import deploy_s73_daily as d73

ROOT_LIVE = d73.PREV_LIVE
TASK = 'Hermes-RTC-S72-Trial'
PORT = 8856


def ps(script, peer=None):
    prefix = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
    args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
            base64.b64encode((prefix + script).encode('utf-16-le')).decode()]
    if peer:
        args = ['ssh', *d73.old.options(peer), '-o', 'StrictHostKeyChecking=yes', d73.old.target(peer), *args]
    return sp.check_output(args, timeout=45).decode('utf-8', 'replace').strip()


PEERS = [('192.168.6.3', '147kf-59', 'id_ed25519_147', 'rtc_launch.ps1', 'py.exe -3'),
         ('192.168.6.4', 'AI9H365-880M', 'id_ed25519_remote', 'rtc_launch_ai9.ps1',
          'C:/rtc/s63-trial/runtime/python.exe')]


def main():
    for peer in PEERS:
        out = ps(f"""$p='C:/rtc/{peer[3]}'; $b=$p+'.pre-s73.bak'
        if (-not (Test-Path -LiteralPath $b)) {{throw 'no launcher backup'}}
        Copy-Item -LiteralPath $b -Destination $p -Force
        if ((Get-FileHash $p).Hash -ne (Get-FileHash $b).Hash) {{throw 'launcher rollback mismatch'}}
        (Get-FileHash $p -Algorithm SHA256).Hash""", peer)
        print(peer[1], 'LAUNCHER_ROLLED_BACK', out, flush=True)
    pyw = Path(sys._base_executable).with_name('pythonw.exe')
    ps(f"""$n='{d73.TASK}'
    if ($t=Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {{
      Stop-ScheduledTask -TaskName $n; Unregister-ScheduledTask -TaskName $n -Confirm:$false
    }}
    if ($r=Get-NetFirewallRule -Name $n -ErrorAction SilentlyContinue) {{ $r | Remove-NetFirewallRule }}
    $a=New-ScheduledTaskAction -Execute '{pyw}' -Argument '"{ROOT_LIVE/'clipboard_session.py'}" listen "{ROOT_LIVE/'session.json'}"' -WorkingDirectory '{ROOT_LIVE}'
    $p=New-ScheduledTaskPrincipal -UserId 'xj-f{chr(92)}Administrator' -LogonType Interactive -RunLevel Limited
    $s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 8) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName '{TASK}' -Action $a -Principal $p -Settings $s | Out-Null
    Start-ScheduledTask -TaskName '{TASK}'
    (Get-ScheduledTask -TaskName '{TASK}').State""")
    print('HOST_S72_TASK_STARTED', flush=True)


if __name__ == '__main__':
    main()
