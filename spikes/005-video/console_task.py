"""Run a command in xj-f's active interactive session and return its output.

The Hermes process can sit in a *disconnected* session (for example after an RDP
logon moved the console elsewhere). DXGI Desktop Duplication then reports zero
outputs, so any real desktop work has to be launched into the active session with an
interactive-only scheduled task.

    from console_task import run
    text = run([sys.executable, '-u', 'pipeline_spike.py', '--seconds', '8'])
"""
import base64
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

CRLF = chr(13) + chr(10)

TASK_RUN = r"""
$ErrorActionPreference='Stop'
$name='__NAME__'
$log='__LOG__'
$bat='__BAT__'
try{
  schtasks /create /tn $name /tr $bat /sc ONCE /st 00:00 /ru "$env:COMPUTERNAME\Administrator" /it /f | Out-Null
  schtasks /run /tn $name | Out-Null
  $clock=[Diagnostics.Stopwatch]::StartNew(); $seen=0; $started=$false
  while($clock.Elapsed.TotalSeconds -lt __LIMIT__){
    if(Test-Path -LiteralPath $log){
      $rows=@(Get-Content -LiteralPath $log)
      for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}
    }
    $state=(schtasks /query /tn $name /fo LIST 2>$null | Select-String 'Running|正在运行')
    if($state){$started=$true}
    if($started -and -not $state){break}
    if(-not $started -and $clock.Elapsed.TotalSeconds -gt 15 -and (Test-Path -LiteralPath $log)){break}
    Start-Sleep -Milliseconds 200
  }
  if(Test-Path -LiteralPath $log){
    $rows=@(Get-Content -LiteralPath $log)
    for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}
  }
  [Console]::WriteLine('CONSOLE_TASK_DONE')
}finally{
  schtasks /delete /tn $name /f 2>$null | Out-Null
}
"""


def run(command, timeout=180, limit=None, cwd=None):
    """Execute one command inside the active session; returns the captured output."""
    name = 'Hermes-Console-' + secrets.token_hex(6)
    temp = Path(tempfile.gettempdir())
    log = temp / (name + '.log')
    bat = temp / (name + '.bat')
    if log.exists():
        log.unlink()
    line = ' '.join('"%s"' % part if ' ' in part else part for part in command)
    workdir = cwd or os.getcwd()
    body = ('@echo off' + CRLF + 'chcp 65001 >nul' + CRLF
            + 'cd /d "%s"' % workdir + CRLF
            + line + ' > "%s" 2>&1' % log + CRLF)
    bat.write_text(body, encoding='utf-8')
    script = (TASK_RUN.replace('__NAME__', name).replace('__LOG__', str(log))
                      .replace('__BAT__', str(bat)).replace('__LIMIT__', str(limit or timeout)))
    encoded = base64.b64encode(script.encode('utf-16-le')).decode()
    proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive',
                           '-EncodedCommand', encoded],
                          capture_output=True, timeout=timeout + 90)
    text = proc.stdout.decode('utf-8', 'replace')
    for path in (log, bat):
        try:
            path.unlink()
        except OSError:
            pass
    return text


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit('usage: python console_task.py <command ...>')
    print(run(sys.argv[1:]))
