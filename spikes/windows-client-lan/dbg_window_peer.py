"""Measure the deployed client window on the peer: screen, DPI, window rect."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage_pair_trial as S

S.PEER_NAME, S.PEER = '126k-47lp', '192.168.6.146'
S.DEST = 'Administrator@192.168.6.146'
S.SSH_OPTS = [*S.SSH_OPTS, '-o', 'HostKeyAlias=192.168.6.153']
APP = 'C:/rtc-numeric/RemoteClientLanTrial/RemoteClientLanTrial.exe'

start = f'''
$ProgressPreference='SilentlyContinue'
Unregister-ScheduledTask -TaskName 'Hermes-Rtc-Deployed' -Confirm:$false -ErrorAction SilentlyContinue
$action = New-ScheduledTaskAction -Execute '{APP.replace("/", chr(92))}'
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\\$env:USERNAME" -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName 'Hermes-Rtc-Deployed' -Action $action -Principal $principal | Out-Null
Start-ScheduledTask -TaskName 'Hermes-Rtc-Deployed'
Start-Sleep 8
'started'
'''
print(S.ps(start, remote=True).strip()[-30:])

measure = r'''
Add-Type @"
using System;using System.Runtime.InteropServices;using System.Text;
public class W{
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h,out R r);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h,out R r);
 public struct R{public int L,T,Ri,B;}
}
"@
Add-Type -AssemblyName System.Windows.Forms
$p = Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Select-Object -First 1
if ($p) {
  $h = $p.MainWindowHandle; $r = New-Object W+R
  if ($h -ne 0 -and [W]::GetWindowRect($h, [ref]$r)) {
    "hwnd=$h visible=$([W]::IsWindowVisible($h)) minimized=$([W]::IsIconic($h)) rect=$($r.L),$($r.T),$($r.Ri),$($r.B) dpi=$([W]::GetDpiForWindow($h))"
  } else { "hwnd=$h no rect" }
} else { 'no process' }
[System.Windows.Forms.Screen]::AllScreens | ForEach-Object { "screen $($_.DeviceName) bounds=$($_.Bounds) working=$($_.WorkingArea) primary=$($_.Primary)" }
'''
print(S.ps(measure, remote=True)[:900])
