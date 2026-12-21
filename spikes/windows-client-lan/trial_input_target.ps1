param([string]$Root,[ValidateRange(-1,1)][int]$Output=-1)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'trial_foreground.ps1')
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -ReferencedAssemblies 'System.Windows.Forms.dll' -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public static class InputProof {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool SystemParametersInfo(uint action,uint p,[Out]int[] v,uint flags);
    public static string MouseAccel() {
        int[] v=new int[3];
        if (!SystemParametersInfo(3,0,v,0)) throw new InvalidOperationException("cannot read mouse acceleration");
        return String.Join(",",Array.ConvertAll(v,x=>x.ToString()));
    }
}
public class ProofRaw : NativeWindow {
    [StructLayout(LayoutKind.Sequential)] struct Device { public ushort page, usage; public uint flags; public IntPtr hwnd; }
    [DllImport("user32.dll")] static extern bool RegisterRawInputDevices(ref Device d, uint n, uint cb);
    [DllImport("user32.dll")] static extern uint GetRawInputData(IntPtr raw, uint cmd, [Out]byte[] data, ref uint size, uint header);
    readonly string gate;
    public int Dx, Dy, Count;
    public ProofRaw(IntPtr h,string arm) {
        gate=arm;
        AssignHandle(h);
        var d=new Device{page=1,usage=2,flags=0,hwnd=h}; // foreground only; no global input sink
        if (!RegisterRawInputDevices(ref d,1,(uint)Marshal.SizeOf(typeof(Device)))) throw new InvalidOperationException("cannot register Raw Input");
    }
    protected override void WndProc(ref Message m) {
        if (m.Msg==0xff && InputProof.GetForegroundWindow()==Handle && System.IO.File.Exists(gate)) {
            int head=8+2*IntPtr.Size;
            uint n=64;
            var data=new byte[n];
            uint got=GetRawInputData(m.LParam,0x10000003,data,ref n,(uint)head);
            if (got>=head+24 && got<=64 && BitConverter.ToInt32(data,0)==0 && (BitConverter.ToUInt16(data,head)&1)==0) {
                int dx=BitConverter.ToInt32(data,head+12),dy=BitConverter.ToInt32(data,head+16);
                if (dx!=0 || dy!=0) {Dx+=dx; Dy+=dy; Count++;}
            }
        }
        base.WndProc(ref m);
    }
}
'@
[void][InputProof]::SetProcessDPIAware()
$win=New-Object Windows.Forms.Form
$win.Text='Remote Desktop Input Verification'
$win.StartPosition='Manual'
$screen=[Windows.Forms.Screen]::PrimaryScreen.Bounds
if ($Output -ge 0) {
    $raw=& (Join-Path $Root 'runtime/python.exe') -B -c "import ctypes,sys; ctypes.windll.user32.SetProcessDPIAware(); sys.path.insert(0,sys.argv[1]); from input_server import output_rect; print(*output_rect(int(sys.argv[2])))" (Join-Path $Root 'engine/tools') $Output
    if ($LASTEXITCODE -or $raw -notmatch '^(-?[0-9]+) (-?[0-9]+) (-?[0-9]+) (-?[0-9]+)$') {throw 'DXGI test display unavailable'}
    $screen=[Drawing.Rectangle]::new([int]$Matches[1],[int]$Matches[2],[int]$Matches[3],[int]$Matches[4])
    if (!([Windows.Forms.Screen]::AllScreens | Where-Object Bounds -eq $screen)) {throw 'DXGI rectangle is not a real monitor'}
}
$win.Bounds=New-Object Drawing.Rectangle(($screen.X+[int]($screen.Width/2)-310),($screen.Y+[int]($screen.Height/2)-220),620,440)
$win.BackColor=[Drawing.Color]::MidnightBlue
$win.ForeColor=[Drawing.Color]::White
$win.KeyPreview=$true
$win.TopMost=$true

$state=Join-Path $Root 'input-events.txt'
$ready=Join-Path $Root 'input-ready.txt'
$pointed=Join-Path $Root 'input-pointed.flag'
$stop=Join-Path $Root 'input-finish.flag'
Set-Content (Join-Path $Root 'input-target-bounds.txt') ($win.Bounds.ToString()+' screen='+$screen.ToString()+' output='+$Output)
$focusLog=Join-Path $Root 'input-target-focus.txt'
$lastFocus='none'
$arm=Join-Path $Root 'input-arm.flag'
$game=Test-Path -LiteralPath (Join-Path $Root 'verify-game.on')
$ime=Test-Path -LiteralPath (Join-Path $Root 'verify-ime.on')
$imeState=Join-Path $Root 'input-ime.txt'
$edit=$null
if ($ime) {
    $edit=New-Object Windows.Forms.TextBox
    $edit.Multiline=$true; $edit.AcceptsReturn=$true
    # Keep the edit away from the exact video-center hit zoned for the foreground guard.
    $edit.Bounds=New-Object Drawing.Rectangle(28,24,210,100)
    $edit.ImeMode=[Windows.Forms.ImeMode]::NoControl
    $win.Controls.Add($edit)
}
$rawPath=Join-Path $Root 'input-raw.txt'
$beforeAccel=if($game){[InputProof]::MouseAccel()}else{''}
$script:raw=$null
$script:focusAttempted=$false
$script:holdReadyUntil=[DateTime]::UtcNow
$win.Add_MouseDown({if ((Test-Path $arm) -and $_.Button -eq 'Left' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'CLICK_DOWN'}})
$win.Add_MouseUp({if ((Test-Path $arm) -and $_.Button -eq 'Left' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'CLICK_UP'}})
$win.Add_KeyDown({if ((Test-Path $arm) -and $_.KeyCode -eq 'F6' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'KEY_DOWN'}})
$win.Add_KeyUp({if ((Test-Path $arm) -and $_.KeyCode -eq 'F6' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'KEY_UP'}})
if ($game) {
    $win.Add_KeyDown({if ((Test-Path $arm) -and $_.KeyCode -eq 'Escape' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'ESC_DOWN'}})
    $win.Add_KeyUp({if ((Test-Path $arm) -and $_.KeyCode -eq 'Escape' -and [InputProof]::GetForegroundWindow() -eq $win.Handle) {Add-Content -Encoding ascii $state 'ESC_UP'}})
}
$timer=New-Object Windows.Forms.Timer
$timer.Interval=100
$deadline=[DateTime]::UtcNow.AddSeconds(45)
$timer.Add_Tick({
    if ((Test-Path $stop) -or [DateTime]::UtcNow -ge $deadline) {$win.Close();return}
    if (!$script:focusAttempted) {
        $script:focusAttempted=$true
        Add-Content -LiteralPath $focusLog ('shown '+[TrialForeground]::InspectTarget($win.Handle)+' pid='+$PID)
        # A hidden launcher can supply SW_HIDE for the process's first ShowWindow.
        # Make this exact fixture visible after the first message-pump tick.
        [TrialForeground]::ShowOwnTarget($win.Handle,$PID)
        Add-Content -LiteralPath $focusLog ('after-show '+[TrialForeground]::InspectTarget($win.Handle)+' pid='+$PID)
        [void][TrialForeground]::Activate($win.Handle,$PID)
        if ($edit) {$win.ActiveControl=$edit; [void]$edit.Focus()}
        if ($game) {$script:raw=[ProofRaw]::new($win.Handle,$arm)}
        $script:holdReadyUntil=[DateTime]::UtcNow.AddMilliseconds(500)
        return
    }
    if ([DateTime]::UtcNow -lt $script:holdReadyUntil) {return}
    if ([TrialForeground]::CursorOn($win.Handle)) {
        if (!(Test-Path $pointed)) {Set-Content -LiteralPath $pointed 'yes'}
    } elseif (Test-Path $pointed) {Remove-Item -LiteralPath $pointed}
    $front=[InputProof]::GetForegroundWindow() -eq $win.Handle
    if ([string]$front -ne $script:lastFocus) {
        $script:lastFocus=[string]$front
        Add-Content -LiteralPath $focusLog ((Get-Date -Format HH:mm:ss.fff)+' '+$front+' '+[TrialForeground]::FrontProcess())
    }
    [IO.File]::WriteAllText($ready, [string]$front)
    if ($script:raw) {
        [IO.File]::WriteAllText($rawPath,('RAW_EVENTS='+$script:raw.Count+' DX='+$script:raw.Dx+' DY='+$script:raw.Dy+' ACCEL_BEFORE='+$beforeAccel+' ACCEL_NOW='+[InputProof]::MouseAccel()))
    }
    if ($edit -and $edit.Focused -and $front -and (Test-Path -LiteralPath $arm)) {
        $modes=@($edit.Lines | ForEach-Object {
            if ($_ -ceq 'nihao ') {'EN'} elseif ($_ -eq (-join ([char]0x4f60,[char]0x597d))) {'ZH'} else {'incomplete'}
        })
        [IO.File]::WriteAllText($imeState,('IME_LINES='+($modes -join ',')))
    }
})
$timer.Start()
try {[void]$win.ShowDialog()} finally {$timer.Dispose();$win.Dispose();Remove-Item -LiteralPath $ready,$pointed -ErrorAction SilentlyContinue}
