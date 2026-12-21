"""Run a window probe inside the peer's interactive session and print the result."""
import base64
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
S.DEST = 'Administrator@192.168.6.146'
S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
ROOT = 'C:/rtc-numeric/RemoteClientLanTrial'
OUT = ROOT + '/win-probe.json'

S.upload([HERE / 'win_probe.ps1'], ROOT)
body = f"& '{ROOT}/win_probe.ps1' -Root '{ROOT}' -Out '{OUT}'"
encoded = base64.b64encode(body.encode('utf-16le')).decode()
task = 'Hermes-Rtc-WinProbe'
cmd = ("$ProgressPreference='SilentlyContinue'; "
       "Remove-Item -LiteralPath '" + OUT + "' -ErrorAction SilentlyContinue; "
       "$u=(Get-CimInstance Win32_ComputerSystem).UserName; if (-not $u) {throw 'no console user'}; "
       f"$a=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}'; "
       "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 40); "
       f"$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Highest; "
       f"Register-ScheduledTask -TaskName '{task}' -Action $a -Principal $p -Settings $s -Force | Out-Null; "
       f"try {{ Start-ScheduledTask -TaskName '{task}'; $d=[DateTime]::UtcNow.AddSeconds(35); "
       f"do {{Start-Sleep -Milliseconds 400}} until ((Test-Path -LiteralPath '{OUT}') -or [DateTime]::UtcNow -ge $d); "
       f"if (-not (Test-Path -LiteralPath '{OUT}')) {{$i=Get-ScheduledTaskInfo -TaskName '{task}'; throw ('no probe result; task='+$i.LastTaskResult)}}; "
       f"[Convert]::ToBase64String([IO.File]::ReadAllBytes('{OUT}')) }} "
       f"finally {{ Unregister-ScheduledTask -TaskName '{task}' -Confirm:$false }}")
raw = S.ps(cmd, remote=True).strip()
data = json.loads(base64.b64decode(raw).decode('utf-8-sig'))
print(json.dumps(data, ensure_ascii=False, indent=1))
