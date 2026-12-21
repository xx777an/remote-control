param([string]$Root,[string]$Mode,[string]$PeerCode='',[string]$Pin='', [switch]$DropOnly)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$receiptRoot=if ($DropOnly) { Join-Path $Root 'qa-results' } else { $Root }
$published=Join-Path $receiptRoot 'ui-result.txt'
$result=Join-Path $receiptRoot ('ui-result.'+$PID+'.tmp')
try {
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -ReferencedAssemblies 'Accessibility.dll','System.Drawing.dll' -TypeDefinition @'
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class TrialWin {
    [DllImport("user32.dll", CharSet=CharSet.Unicode, SetLastError=true)] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr rc);
    [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out object obj);

    private delegate bool Each(IntPtr h, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumChildWindows(IntPtr h, Each e, IntPtr d);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] private static extern int GetClassName(IntPtr h, StringBuilder name, int size);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr h, out Rect r);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr h, out Rect r);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int height, uint flags);
    public static string Bounds(IntPtr h) {
        Rect r;
        if (!GetWindowRect(h,out r)) throw new InvalidOperationException("no viewer bounds");
        return r.L+","+r.T+","+r.R+","+r.B;
    }
    public static bool ResizeForTest(IntPtr h) { return SetWindowPos(h,IntPtr.Zero,0,0,685,451,0x16); }
    public static bool PlaceFixture(IntPtr h,int x,int y,int width,int height) {
        return SetWindowPos(h,IntPtr.Zero,x,y,width,height,0x14);
    }
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr h, ref Pt p);
    [DllImport("user32.dll")] private static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] private static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
    public static IntPtr TabBar(IntPtr parent) { return FindWindowEx(parent, IntPtr.Zero, "RTCDisplayTabs", null); }
    [DllImport("user32.dll")] private static extern uint GetDpiForWindow(IntPtr h);
    public static IntPtr TabPoint(IntPtr h, bool outside) {
        int dpi=(int)GetDpiForWindow(h);
        Rect r;
        if (!GetClientRect(h,out r) || dpi<=0) throw new InvalidOperationException("no viewer tab geometry");
        int button=Math.Min(46*dpi/96,r.R/4), controls=r.R-3*button;
        int start=controls>=240*dpi/96 ? 104*dpi/96 : 0;
        int left=start+154*dpi/96, right=Math.Min(left+154*dpi/96,controls-42*dpi/96);
        if (right-left<8) throw new InvalidOperationException("second tab not visible");
        return new IntPtr(((outside ? 160 : 12)*dpi/96 << 16) | ((left+right)/2));
    }
    [StructLayout(LayoutKind.Sequential)] private struct Rect {public int L,T,R,B;}
    [StructLayout(LayoutKind.Sequential)] private struct Pt {public int X,Y;}
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out Pt p);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    public static string Cursor() { Pt p; if(!GetCursorPos(out p)) throw new InvalidOperationException("no cursor position"); return p.X+","+p.Y; }
    public static IntPtr MousePoint(IntPtr h, bool right) {
        Rect r;
        if (!GetClientRect(h,out r) || r.R<200 || r.B<160) throw new InvalidOperationException("no viewer client rect");
        return new IntPtr((r.B/2 << 16) | (right ? 3*r.R/5 : 2*r.R/5));
    }
    public static IntPtr RelativePoint(IntPtr h, int dx, int dy) {
        Rect r;
        if (!GetClientRect(h,out r) || r.R<200 || r.B<160) throw new InvalidOperationException("no game viewport");
        return new IntPtr(((r.B/2+dy)<<16)|(r.R/2+dx));
    }
    public static int FrameColors(IntPtr h) {
        Rect r; var p=new Pt();
        if (!GetClientRect(h,out r) || !ClientToScreen(h,ref p) || r.R<160 || r.B<100) throw new InvalidOperationException("viewer viewport is invalid");
        var colors=new HashSet<int>();
        using (var b=new System.Drawing.Bitmap(r.R,r.B)) {
            using (var g=System.Drawing.Graphics.FromImage(b)) {
                if (GetForegroundWindow()==h) {
                    g.CopyFromScreen(p.X+r.R/2-60,p.Y+r.B/2-40,r.R/2-60,r.B/2-40,new System.Drawing.Size(120,80));
                    if (GetForegroundWindow()!=h) throw new InvalidOperationException("foreground changed during capture");
                } else {
                    var dc=g.GetHdc();
                    try { if (!PrintWindow(h,dc,3)) throw new InvalidOperationException("PrintWindow failed"); }
                    finally {g.ReleaseHdc(dc);}
                }
            }
            for (int x=r.R/2-60;x<r.R/2+60;x+=3) for(int y=r.B/2-40;y<r.B/2+40;y+=3) colors.Add(b.GetPixel(x,y).ToArgb());
        }
        return colors.Count;
    }
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, StringBuilder l);
    public static string Text(IntPtr h) { var sb=new StringBuilder(64); SendMessage(h, 0xD, (IntPtr)sb.Capacity, sb); return sb.ToString(); }
    public static IntPtr DeviceInput(IntPtr parent) {
        var hits = new List<IntPtr>();
        EnumChildWindows(parent, delegate(IntPtr h, IntPtr data) {
            var name = new StringBuilder(128);
            GetClassName(h, name, name.Capacity);
            if (name.ToString().IndexOf(".EDIT.", StringComparison.OrdinalIgnoreCase) < 0) return true;
            IntPtr mask;
            if (SendMessageTimeout(h, 0xD2, IntPtr.Zero, IntPtr.Zero, 2, 1000, out mask) != IntPtr.Zero && mask == IntPtr.Zero) hits.Add(h);
            return true;
        }, IntPtr.Zero);
        if (hits.Count == 0) throw new InvalidOperationException("expected one unmasked edit, found 0");
        if (hits.Count > 1) {
            // A revealed password box is also an unmasked edit; the device code is the
            // only one whose text is nine digits, so prefer it over positional guessing.
            foreach (var hit in hits) {
                var text = Text(hit);
                if (text.Length == 9) { var all = true; foreach (var c in text) if (c < '0' || c > '9') all = false; if (all) return hit; }
            }
        }
        return hits[0];
    }
    public static IntPtr PasswordEdit(IntPtr parent, bool host) {
        Rect device;
        if (!GetWindowRect(DeviceInput(parent), out device)) throw new InvalidOperationException("no device edit bounds");
        var hits = new List<IntPtr>();
        int protectedEdits = 0;
        EnumChildWindows(parent, delegate(IntPtr h, IntPtr data) {
            var name = new StringBuilder(128);
            GetClassName(h, name, name.Capacity);
            if (name.ToString().IndexOf(".EDIT.", StringComparison.OrdinalIgnoreCase) < 0) return true;
            IntPtr mask;
            if (SendMessageTimeout(h, 0xD2, IntPtr.Zero, IntPtr.Zero, 2, 1000, out mask) == IntPtr.Zero || mask == IntPtr.Zero) return true;
            protectedEdits++;
            Rect r;
            if (GetWindowRect(h, out r) && (host ? r.R < device.L : r.L == device.L)) hits.Add(h);
            return true;
        }, IntPtr.Zero);
        if (protectedEdits != 2 || hits.Count != 1) throw new InvalidOperationException("unexpected fixture password controls");
        return hits[0];
    }
    public static void Click(IntPtr h) {
        Guid iid = typeof(Accessibility.IAccessible).GUID;
        object obj;
        Marshal.ThrowExceptionForHR(AccessibleObjectFromWindow(h, 0xfffffffc, ref iid, out obj));
        ((Accessibility.IAccessible)obj).accDoDefaultAction(0);
    }
}
'@
function WindowMsg([IntPtr]$h,[uint32]$m,[IntPtr]$w,[IntPtr]$l) {
    if ($h -eq [IntPtr]::Zero) {throw 'control has no native window'}
    $rc=[IntPtr]::Zero
    if ([TrialWin]::SendMessageTimeout($h,$m,$w,$l,2,2000,[ref]$rc) -eq [IntPtr]::Zero) {throw 'control message failed'}
}
[void][TrialWin]::SetProcessDPIAware()
$app=Join-Path $Root 'RemoteClientLanTrial.exe'
$p=Get-Process RemoteClientLanTrial -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $app} | Select-Object -First 1
if (-not $p -and $Mode -eq 'close') { Set-Content $result 'CLOSED'; exit 0 }
if (-not $p) {
    $env:RTC_VIEWER_METRICS=Join-Path $Root 'ui-viewer.json'
    Remove-Item -LiteralPath $env:RTC_VIEWER_METRICS -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $Root 'ui-viewer.log') -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath ($env:RTC_VIEWER_METRICS + '.display-1.json') -ErrorAction SilentlyContinue
    $p=Start-Process -FilePath $app -WorkingDirectory $Root -PassThru
}
$deadline=[DateTime]::UtcNow.AddSeconds(12)
do {
    Start-Sleep -Milliseconds 200
    $p.Refresh()
    $hwnd=$p.MainWindowHandle
} until ($hwnd -ne [IntPtr]::Zero -or $p.HasExited -or [DateTime]::UtcNow -ge $deadline)
if ($hwnd -eq [IntPtr]::Zero) {throw 'no trial window'}
$win=[Windows.Automation.AutomationElement]::FromHandle($hwnd)
function TextName([string]$codes) { -join ($codes.Split(',') | ForEach-Object {[char][Convert]::ToInt32($_,16)}) }
function Element([string]$codes) {
    $name=TextName $codes
    $cond=New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::NameProperty,$name)
    $el=$win.FindFirst([Windows.Automation.TreeScope]::Descendants,$cond)
    if (-not $el) {throw ('element absent ' + $codes)}
    return $el
}
function InvokeButton([string]$codes) {
    $el=Element $codes
    $until=[DateTime]::UtcNow.AddSeconds(9)
    while (-not $el.Current.IsEnabled -and [DateTime]::UtcNow -lt $until) {Start-Sleep -Milliseconds 150}
    if (-not $el.Current.IsEnabled) {throw ('disabled ' + $codes)}
    $h=[IntPtr]$el.Current.NativeWindowHandle
    [TrialWin]::Click($h)
}
function SetEdit([IntPtr]$edit,[string]$value) {
    $buf=[Runtime.InteropServices.Marshal]::StringToHGlobalUni($value)
    try {
        WindowMsg $edit 0xB1 ([IntPtr]::Zero) ([IntPtr](-1))
        WindowMsg $edit 0xC2 ([IntPtr]::Zero) $buf
    } finally {[Runtime.InteropServices.Marshal]::ZeroFreeGlobalAllocUnicode($buf)}
}

function FixturePin {
    $file=Join-Path $Root 'device/qa-fixture-pin.txt'
    $pin=[IO.File]::ReadAllText($file).Trim()
    Remove-Item -LiteralPath $file
    if ($pin -notmatch '^[0-9]{6}$') {throw 'invalid disposable fixture pin'}
    return $pin
}
function HasName([string]$codes) {
    $name=TextName $codes
    $cond=New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::NameProperty,$name)
    return [bool]$win.FindFirst([Windows.Automation.TreeScope]::Descendants,$cond)
}
if ($Mode -eq 'arm') {
    if (HasName '5173,95ED,5BC6,7801') { 'ARMED password=on' }
    elseif (HasName '542F,7528,5BC6,7801') { 'ARMED password=off' }
    else { 'ARMED password=unknown' }
}
if ($Mode -in 'request','fixture-direct','fixture-target') {
    SetEdit ([TrialWin]::DeviceInput($hwnd)) $PeerCode
}
if ($Mode -in 'request','fixture-saved-request') {
    InvokeButton '53D1,8D77,7533,8BF7'
}
if ($Mode -eq 'allow') {InvokeButton '63A5,53D7,7533,8BF7'}
if ($Mode -eq 'deny') {InvokeButton '62D2,7EDD,7533,8BF7'}
if ($Mode -eq 'end') {InvokeButton '53D6,6D88,0020,002F,0020,65AD,5F00'}
if ($Mode -eq 'fixture-arm') {
    SetEdit ([TrialWin]::PasswordEdit($hwnd,$true)) (FixturePin)
    InvokeButton '542F,7528,0020,002F,0020,66F4,65B0,5BC6,7801'
}
if ($Mode -in 'fixture-direct','fixture-current-target') {
    SetEdit ([TrialWin]::PasswordEdit($hwnd,$false)) (FixturePin)
    InvokeButton '7528,5BC6,7801,8FDE,63A5'
}
if ($Mode -eq 'fixture-remember') {InvokeButton '8BB0,4F4F,5BC6,7801'}
if ($Mode -eq 'fixture-remember-code') {InvokeButton '8BB0,4F4F,8BBE,5907,7801'}
if ($Mode -eq 'fixture-saved-connect') {InvokeButton '7528,5BC6,7801,8FDE,63A5'}
if ($Mode -eq 'fixture-forget') {InvokeButton '6E05,9664,6B64,8BBE,5907,7684,8BB0,5F55'}
if ($Mode -eq 'close') {
    if (-not $p.CloseMainWindow() -or -not $p.WaitForExit(7000)) {throw 'window did not close'}
    Set-Content $result 'CLOSED'; exit 0
}
if ($Mode -eq 'cursor') { Set-Content $result ('CURSOR '+[TrialWin]::Cursor()); exit 0 }
if ($Mode -eq 'target-start') {
    foreach ($name in 'input-events.txt','input-ready.txt','input-pointed.flag','input-finish.flag','input-arm.flag','input-target-focus.txt') {
        Remove-Item -LiteralPath (Join-Path $Root $name) -ErrorAction SilentlyContinue
    }
    $script=Join-Path $Root 'trial_input_target.ps1'
    if ($PeerCode -and $PeerCode -notmatch '^[01]$') {throw 'unexpected target screen'}
    $command="& '$script' -Root '$Root'"
    if ($PeerCode) {$command+=' -Output '+$PeerCode}
    $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $target=Start-Process wscript.exe -PassThru -ArgumentList @('//B','//Nologo',('"'+(Join-Path $Root 'trial_quiet.vbs')+'"'),$encoded)
    $ready=Join-Path $Root 'input-ready.txt'
    $until=[DateTime]::UtcNow.AddSeconds(6)
    do {Start-Sleep -Milliseconds 150} until ((Test-Path $ready) -or [DateTime]::UtcNow -ge $until)
    if (!(Test-Path $ready)) {throw 'input target not ready'}
    . (Join-Path $Root 'trial_foreground.ps1')
    Set-Content $result ('TARGET_READY foreground='+[IO.File]::ReadAllText($ready)+' process='+[TrialForeground]::FrontProcess()); exit 0
}
if ($Mode -eq 'target-check') {
    $ready=Join-Path $Root 'input-ready.txt'
    if ((Test-Path $ready) -and [IO.File]::ReadAllText($ready) -eq 'True' -and (Test-Path (Join-Path $Root 'input-pointed.flag'))) {
        Set-Content $result 'TARGET_POINTED'
    } else {
        $focus=if(Test-Path $ready){[IO.File]::ReadAllText($ready)}else{'expired'}
        $bounds=Get-Content (Join-Path $Root 'input-target-bounds.txt')
        $transitions=Get-Content (Join-Path $Root 'input-target-focus.txt') -Tail 8
        Set-Content $result ('TARGET_NOT_POINTED foreground='+$focus+' cursor='+[TrialWin]::Cursor()+' '+$bounds+' focusHistory='+($transitions -join ','))
    }
    exit 0
}
if ($Mode -eq 'host-input-log') {
    $children=@(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
        $_.ExecutablePath -eq (Join-Path $Root 'runtime\python.exe') -and $_.CommandLine -match 'rtc-lan-lease-[^\s]+?[/\\]tools[/\\]input_server[.]py'
    })
    if ($children.Count -ne 1 -or $children[0].CommandLine -notmatch '"([^"\r\n]+?rtc-lan-lease-[^"\\/]+)[\\/]tools[\\/]input_server[.]py"|([^ "\r\n]+?rtc-lan-lease-[^"\\/ ]+)[\\/]tools[\\/]input_server[.]py') {
        Set-Content $result ('HOST_INPUT_LOG workers='+$children.Count); exit 0
    }
    $workerRoot=$Matches[1]; if (!$workerRoot) {$workerRoot=$Matches[2]}
    $data=@(Get-Content -LiteralPath (Join-Path $workerRoot 'input_server.py.log') -Tail 14)
    Set-Content $result ('HOST_INPUT_LOG '+($data -join ' | ')); exit 0
}
if ($Mode -eq 'target-result') {
    $events=Join-Path $Root 'input-events.txt'
    $text=if(Test-Path $events){(Get-Content $events) -join ','}else{'none'}
    Set-Content (Join-Path $Root 'input-finish.flag') 'stop'
    $until=[DateTime]::UtcNow.AddSeconds(2)
    while ((Test-Path (Join-Path $Root 'input-ready.txt')) -and [DateTime]::UtcNow -lt $until) {Start-Sleep -Milliseconds 100}
    Set-Content $result ('TARGET_EVENTS='+$text); exit 0
}
if ($Mode -eq 'input-link') {
    if ($PeerCode -notmatch '^p (2500|7500) 5000$') {throw 'invalid fixture position'}
    $path=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $view=@(Get-CimInstance Win32_Process -Filter "Name='ffdec_client.exe'" | Where-Object {$_.ExecutablePath -eq $path})
    if ($view.Count -ne 1 -or $view[0].CommandLine -notmatch '--input 127[.]0[.]0[.]1:([0-9]{1,5})( |$)') {throw 'fixture viewer input unavailable'}
    $port=[int]$Matches[1]
    $client=New-Object Net.Sockets.TcpClient
    try {
        if (!$client.ConnectAsync('127.0.0.1',$port).Wait(2000) -or !$client.Connected) {throw 'fixture input proxy did not connect'}
        $bytes=[Text.Encoding]::ASCII.GetBytes('o 0'+[char]10+$PeerCode+[char]10)
        $client.GetStream().Write($bytes,0,$bytes.Length)
        Start-Sleep -Milliseconds 500
    } finally {$client.Dispose()}
    Set-Content $result 'INPUT_LINK_SENT'; exit 0
}
if ($Mode -eq 'display-modes') {
    $path=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $view=@(Get-CimInstance Win32_Process -Filter "Name='ffdec_client.exe'" | Where-Object {$_.ExecutablePath -eq $path})
    if ($view.Count -ne 1 -or $view[0].CommandLine -notmatch '--control 127[.]0[.]0[.]1:([0-9]{1,5})( |$)') {throw 'trial viewer control not unique'}
    $port=[int]$Matches[1]
    $vp=Get-Process -Id $view[0].ProcessId
    $h=$vp.MainWindowHandle
    $bar=[TrialWin]::TabBar($h)
    if ($h -eq [IntPtr]::Zero -or $bar -eq [IntPtr]::Zero) {throw 'viewer/title not ready'}
    function OutputNow {
        $q=[Net.HttpWebRequest]::Create("http://127.0.0.1:$port/outputs")
        $q.Proxy=$null; $q.Timeout=900; $q.ReadWriteTimeout=900
        $a=$q.GetResponse()
        try {$reader=[IO.StreamReader]::new($a.GetResponseStream()); ($reader.ReadToEnd() | ConvertFrom-Json).current}
        finally {$a.Dispose()}
    }
    function SwitchDisplay([int]$expected) {
        WindowMsg $h 0x100 ([IntPtr]0x7B) ([IntPtr]::Zero)
        $until=[DateTime]::UtcNow.AddSeconds(5)
        do {Start-Sleep -Milliseconds 150; $current=OutputNow} until ($current -eq $expected -or [DateTime]::UtcNow -ge $until)
        if ($current -ne $expected) {throw ('screen not switched, observed='+$current+' expected='+$expected)}
    }
    $normal=[TrialWin]::Bounds($h)
    if (![TrialWin]::ResizeForTest($h)) {throw 'fixture resize refused'}
    $small=[TrialWin]::Bounds($h)
    if ($small -eq $normal) {throw 'window did not resize'}
    WindowMsg $h 0x112 ([IntPtr]0xF030) ([IntPtr]::Zero)
    if (![TrialWin]::IsZoomed($h)) {throw 'maximize did not take effect'}
    WindowMsg $h 0x112 ([IntPtr]0xF120) ([IntPtr]::Zero)
    if ([TrialWin]::IsZoomed($h) -or [TrialWin]::Bounds($h) -ne $small) {throw 'maximize did not restore'}
    WindowMsg $h 0x100 ([IntPtr]0x7A) ([IntPtr]::Zero)
    if ([TrialWin]::IsWindowVisible($bar) -or [TrialWin]::Bounds($h) -eq $small) {throw 'F11 did not enter fullscreen'}
    WindowMsg $h 0x100 ([IntPtr]0x7A) ([IntPtr]::Zero)
    if (![TrialWin]::IsWindowVisible($bar) -or [TrialWin]::Bounds($h) -ne $small) {throw 'F11 did not restore window'}
    $log=Join-Path $Root 'ui-viewer.log'
    $n=(Get-Item -LiteralPath $log).Length
    WindowMsg $h 0x100 ([IntPtr]0x77) ([IntPtr]::Zero)
    WindowMsg $h 0x100 ([IntPtr]0x77) ([IntPtr]::Zero)
    Start-Sleep -Milliseconds 300
    $bytes=[IO.File]::ReadAllBytes($log)
    $txt=[Text.Encoding]::UTF8.GetString($bytes,[int]$n,[int]($bytes.Length-$n))
    if (!$txt.Contains((TextName '88AB,63A7,7AEF,5149,6807')) -or !$txt.Contains((TextName '4E3B,63A7,7AEF,5149,6807'))) {throw 'F8 did not report both cursor modes'}
    if ((OutputNow) -ne 0) {throw 'expected starting display zero'}
    SwitchDisplay 1
    Start-Sleep -Milliseconds 1400
    SwitchDisplay 0
    Set-Content $result 'QA_DISPLAY_MODES resize=1 maximize=1 fullscreen_restore=1 cursor_mode_toggle=1 outputs=0,1,0'; exit 0
}
if ($Mode -in 'detach','detach-hold') {
    $viewPath=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $first=@(Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $viewPath -and $_.MainWindowHandle})
    if ($first.Count -ne 1) {throw 'expected one viewing window'}
    $h=$first[0].MainWindowHandle
    $bar=[TrialWin]::TabBar($h)
    WindowMsg $bar 0x201 ([IntPtr]::Zero) ([TrialWin]::TabPoint($h,$false))
    WindowMsg $bar 0x200 ([IntPtr]::Zero) ([TrialWin]::TabPoint($h,$true))
    WindowMsg $bar 0x202 ([IntPtr]::Zero) ([TrialWin]::TabPoint($h,$true))
    $until=[DateTime]::UtcNow.AddSeconds(8)
    do {
        Start-Sleep -Milliseconds 300
        $child=Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $viewPath -and $_.MainWindowHandle -and $_.Id -ne $first[0].Id} | Select-Object -First 1
    } until ($child -or [DateTime]::UtcNow -ge $until)
    if (!$child) {throw 'detached window missing'}
    Start-Sleep -Seconds 2
    if ($Mode -eq 'detach-hold') {
        if (![TrialWin]::IsWindowVisible($h) -or ![TrialWin]::IsWindowVisible($child.MainWindowHandle)) {throw 'two visible windows required'}
        Add-Type -AssemblyName System.Windows.Forms
        $area=[Windows.Forms.Screen]::FromHandle($h).WorkingArea
        if ($area.Width -lt 1420 -or $area.Height -lt 520) {throw 'controller display too small for two separated test viewports'}
        if (![TrialWin]::PlaceFixture($h,$area.Left+25,$area.Top+30,685,451) -or
            ![TrialWin]::PlaceFixture($child.MainWindowHandle,$area.Left+710,$area.Top+30,685,451)) {throw 'could not separate the two owned windows'}
        Set-Content $result ('TWO_VIEWERS_LIVE pids='+$first[0].Id+','+$child.Id); exit 0
    }
    $a=[TrialWin]::FrameColors($h); $b=[TrialWin]::FrameColors($child.MainWindowHandle)
    WindowMsg $child.MainWindowHandle 0x10 ([IntPtr]::Zero) ([IntPtr]::Zero)
    if (!$child.WaitForExit(12000)) {throw 'detached window did not close'}
    $decoded=Get-Content -Raw -LiteralPath (Join-Path $Root 'ui-viewer.json.display-1.json') | ConvertFrom-Json
    if ($a -lt 4 -or $decoded.presented -lt 1 -or ($decoded.video -join 'x') -ne '1920x1080') {throw 'detached or docked presentation not proved'}
    Set-Content $result ('TWO_VIEWERS colors='+$a+','+$b+' detached='+($decoded.video -join 'x')+' presented='+$decoded.presented); exit 0
}
if ($Mode -eq 'detach-finish') {
    $viewPath=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $view=@(Get-CimInstance Win32_Process -Filter "Name='ffdec_client.exe'" | Where-Object {$_.ExecutablePath -eq $viewPath -and $_.CommandLine -match '--display-output "?1"?( |$)'})
    if ($view.Count -ne 1) {throw 'detached window not unique'}
    $vp=Get-Process -Id $view[0].ProcessId
    if (!$vp.MainWindowHandle) {throw 'detached window missing'}
    WindowMsg $vp.MainWindowHandle 0x10 ([IntPtr]::Zero) ([IntPtr]::Zero)
    if (!$vp.WaitForExit(10000)) {throw 'detached window did not close'}
    $m=Get-Content -Raw -LiteralPath (Join-Path $Root 'ui-viewer.json.display-1.json') | ConvertFrom-Json
    if ($m.presented -lt 1) {throw 'no detached presentation'}
    Set-Content $result ('DETACHED_PRESENTED='+$m.presented+' VIDEO='+($m.video -join 'x')); exit 0
}
if ($Mode -in 'viewer','mouse-left','mouse-right','verify-input','input-point','verify-game','verify-ime','verify-input-return') {
    $viewPath=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    if ($PeerCode) {
        if ($Mode -notin 'input-point','verify-input','verify-input-return' -or $PeerCode -notmatch '^[01]$') {throw 'invalid window selection'}
        $views=@(Get-CimInstance Win32_Process -Filter "Name='ffdec_client.exe'" | Where-Object {$_.ExecutablePath -eq $viewPath})
        if ($views.Count -ne 2) {throw 'not exactly two fixture viewers'}
        $matched=@($views | Where-Object { if($PeerCode -eq '1') {$_.CommandLine -match '--display-output "?1"?( |$)'} else {$_.CommandLine -notmatch '--display-output( |$)'} })
        if ($matched.Count -ne 1) {throw 'requested viewer was not uniquely owned'}
        $vp=Get-Process -Id $matched[0].ProcessId
    } else {$vp=Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $viewPath} | Select-Object -First 1}
    if (-not $vp -or $vp.MainWindowHandle -eq [IntPtr]::Zero) {throw 'viewer missing'}

    if ($Mode -eq 'verify-ime') {
        . (Join-Path $Root 'trial_foreground.ps1')
        $h=$vp.MainWindowHandle
        function TestKey([int]$key) {
            if (![TrialForeground]::CursorOn($h)) {throw 'IME fixture viewer is not focused and hit'}
            WindowMsg $h 0x100 ([IntPtr]$key) ([IntPtr]::Zero)
            Start-Sleep -Milliseconds 23
            WindowMsg $h 0x101 ([IntPtr]$key) ([IntPtr]::Zero)
            Start-Sleep -Milliseconds 50
        }
        for ($row=0; $row -lt 3; $row++) {
            if ($row) {TestKey 0x10; Start-Sleep -Milliseconds 310}
            foreach ($vk in 0x4E,0x49,0x48,0x41,0x4F,0x20) { TestKey $vk }
            Start-Sleep -Milliseconds 320
            TestKey 0x0D
        }
        Set-Content $result 'IME_KEYS_SENT'; exit 0
    }
    if ($Mode -eq 'verify-game') {
        . (Join-Path $Root 'trial_foreground.ps1')
        $h=$vp.MainWindowHandle
        if (![TrialForeground]::CursorOn($h)) {throw 'viewer not in foreground and hit; no game input sent'}
        $trace=Join-Path $Root 'ui-viewer.log'
        $n=(Get-Item -LiteralPath $trace).Length
        WindowMsg $h 0x100 ([IntPtr]0x78) ([IntPtr]::Zero)
        try {
            Start-Sleep -Milliseconds 260
            $traceBytes=[IO.File]::ReadAllBytes($trace)
            $tail=[Text.Encoding]::UTF8.GetString($traceBytes,[int]$n,[int]($traceBytes.Length-$n))
            if (!$tail.Contains((TextName '6E38,620F,6A21,5F0F,5DF2,6FC0,6D3B')) -or ![TrialForeground]::CursorOn($h)) {throw 'F9 did not activate owned game surface'}
            WindowMsg $h 0x200 ([IntPtr]::Zero) ([TrialWin]::RelativePoint($h,17,9))
            Start-Sleep -Milliseconds 180
            if (![TrialForeground]::CursorOn($h)) {throw 'viewer lost focus; no further input sent'}
            WindowMsg $h 0x200 ([IntPtr]::Zero) ([TrialWin]::RelativePoint($h,19,-4))
            Start-Sleep -Milliseconds 360
            if (![TrialForeground]::CursorOn($h)) {throw 'viewer lost focus; no Esc sent'}
            WindowMsg $h 0x100 ([IntPtr]0x1B) ([IntPtr]::Zero)
            WindowMsg $h 0x101 ([IntPtr]0x1B) ([IntPtr]::Zero)
        } finally {WindowMsg $h 0x100 ([IntPtr]0x78) ([IntPtr]::Zero)}
        Set-Content $result 'GAME_MESSAGES_SENT'; exit 0
    }
    if ($Mode -in 'verify-input','input-point','verify-input-return') {
        . (Join-Path $Root 'trial_foreground.ps1')
        $h=$vp.MainWindowHandle
        if ($Mode -eq 'input-point') {
            if ($PeerCode -eq '1' -and [TrialForeground]::GetForegroundWindow() -ne $h) {
                $dock=@($views | Where-Object {$_.CommandLine -notmatch '--display-output( |$)'})
                if ($dock.Count -ne 1) {throw 'dock viewer not unique'}
                $dockH=(Get-Process -Id $dock[0].ProcessId).MainWindowHandle
                if ($dockH -ne [IntPtr]::Zero -and [TrialForeground]::GetForegroundWindow() -eq $dockH) {
                    $bar=[TrialWin]::TabBar($dockH)
                    if ($bar -eq [IntPtr]::Zero) {throw 'owned display tab bar missing'}
                    $pt=[TrialWin]::TabPoint($dockH,$false)
                    WindowMsg $bar 0x201 ([IntPtr]::Zero) $pt
                    WindowMsg $bar 0x202 ([IntPtr]::Zero) $pt
                }
            }
            if (![TrialForeground]::Activate($h,$vp.Id)) {throw ('viewer activation refused; foreground process='+[TrialForeground]::FrontProcess())}
            if (![TrialForeground]::MoveToCenter($h,$vp.Id)) {
                $observed=[TrialForeground]::InspectTarget($h)
                throw ('viewer center cannot receive foreground pointer; '+$observed+' ownpid='+$vp.Id+' bounds='+[TrialWin]::Bounds($h)+' foreground=' + ([TrialForeground]::GetForegroundWindow() -eq $h))
            }
            # Also exercise the actual viewer move handler if the pointer did not change.
            $where=[TrialWin]::MousePoint($h,$true).ToInt64()
            $where=[IntPtr](($where -band 0xffff0000) -bor [int](($where -band 0xffff)*5/6))
            WindowMsg $h 0x200 ([IntPtr]::Zero) $where
            Set-Content $result 'INPUT_POINT_SENT'; exit 0
        }
        if ($Mode -eq 'verify-input-return') {
            if ($PeerCode -ne '1') {throw 'return check requires detached viewer on output 1'}
            $dock=@($views | Where-Object {$_.CommandLine -notmatch '--display-output( |$)'})
            if ($dock.Count -ne 1) {throw 'expected one docked viewer'}
            $main=Get-Process -Id $dock[0].ProcessId
            $mainH=$main.MainWindowHandle
            if (![TrialWin]::IsWindowVisible($mainH) -or ![TrialWin]::IsWindowVisible($h)) {throw 'expected both owned viewers to be visible'}
            $front=[TrialWin]::GetForegroundWindow()
            if ($front -ne $h -and ($front -ne $mainH -or ![TrialForeground]::ActivateFrom($h,$vp.Id,$mainH))) {
                throw ('owned-viewer focus preflight failed; foreground='+[TrialForeground]::FrontProcess())
            }
            if (![TrialForeground]::TestClickAndKey($h,$vp.Id)) {
                throw ('detached viewer lost foreground or hit-test; foreground='+[TrialForeground]::FrontProcess())
            }
            if (![TrialForeground]::ActivateFrom($mainH,$main.Id,$h) -or [TrialWin]::GetForegroundWindow() -ne $mainH -or
                ![TrialWin]::IsWindowVisible($h)) {throw ('focus did not return with both windows open; foreground='+[TrialForeground]::FrontProcess())}
            Set-Content $result ('QA_DUAL_RETURN_FOCUS main='+$main.Id+' detached='+$vp.Id); exit 0
        }
        if (![TrialForeground]::TestClickAndKey($h,$vp.Id)) {throw 'viewer lost foreground or click hit-test failed'}
        Set-Content $result 'INPUT_SENT'; exit 0
    }
    if ($Mode -ne 'viewer') {
        $h=$vp.MainWindowHandle
        if ([TrialWin]::GetForegroundWindow() -ne $h) {
            [void][TrialWin]::SetForegroundWindow($h)
            Start-Sleep -Milliseconds 200
        }
        if ([TrialWin]::GetForegroundWindow() -ne $h) {throw 'viewer is not foreground; no input sent'}
        WindowMsg $h 0x200 ([IntPtr]::Zero) ([TrialWin]::MousePoint($h,$Mode -eq 'mouse-right'))
        Set-Content $result 'MOUSE_SENT'; exit 0
    }
    $colors=[TrialWin]::FrameColors($vp.MainWindowHandle)
    if ($colors -lt 4) {throw ('viewer image is blank, colors='+$colors)}
    Set-Content $result ('VIEWER '+$vp.Id+' hwnd='+$vp.MainWindowHandle+' colors='+$colors); exit 0
}
if ($Mode -eq 'video-probe') {
    $path=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $vp=@(Get-CimInstance Win32_Process -Filter "Name='ffdec_client.exe'" | Where-Object {$_.ExecutablePath -eq $path})
    if ($vp.Count -ne 1 -or $vp[0].CommandLine -notmatch '--url (http://127[.]0[.]0[.]1:[0-9]{1,5}/live)( |$)') {throw 'viewer video port unavailable'}
    $viewerCommand=$vp[0].CommandLine
    $appParent=Get-CimInstance Win32_Process -Filter ('ProcessId='+$vp[0].ParentProcessId)
    $traceInfo='APP_PARENT='+$appParent.Name+' COMMAND_TAIL='+$viewerCommand.Substring([Math]::Max(0,$viewerCommand.Length-130))
    $videoUrl=$Matches[1]
    $flag=($viewerCommand -match '--json ')

    $out=Join-Path $Root 'probe-stdout.txt'
    $err=Join-Path $Root 'probe-stderr.txt'
    $probe=Start-Process -FilePath $path -ArgumentList @('--url',$videoUrl,'--seconds','3','--json',('"'+(Join-Path $Root 'probe.json')+'"')) -WorkingDirectory (Split-Path $path) -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $null=$probe.Handle
    if (!$probe.WaitForExit(10000)) {$probe.Kill(); $probe.WaitForExit(2000) | Out-Null}
    Set-Content -Encoding UTF8 $result @('DECODE_PROBE_RC='+$probe.ExitCode+' APP_METRICS_ARG='+$flag)
    Add-Content -Encoding UTF8 $result $traceInfo
    Get-Content -Encoding UTF8 $out,$err -Tail 24 | Add-Content -Encoding UTF8 $result
    exit 0
}
if ($Mode -eq 'viewer-finish') {
    $vp=Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq (Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)} | Select-Object -First 1
    if (-not $vp -or -not $vp.MainWindowHandle) {throw 'viewer missing at finish'}
    $null=$vp.Handle
    $front=[TrialWin]::GetForegroundWindow() -eq $vp.MainWindowHandle
    WindowMsg $vp.MainWindowHandle 0x10 ([IntPtr]::Zero) ([IntPtr]::Zero)
    if (!$vp.WaitForExit(9000)) {throw 'viewer did not close cleanly'}
    $file=Join-Path $Root 'ui-viewer.json'
    if (!(Test-Path -LiteralPath $file)) {throw ('viewer has no metrics; exit='+$vp.ExitCode+' foreground='+$front)}
    $m=Get-Content -Raw -LiteralPath $file | ConvertFrom-Json
    Set-Content $result ('PRESENTED='+$m.presented+' DECODED='+$m.decoded+' VIDEO='+($m.video -join 'x')+' FOREGROUND='+$front); exit 0
}
if ($Mode -eq 'code') {
    $nodes=$win.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)
    $code=@($nodes | ForEach-Object {$_.Current.Name} | Where-Object {$_ -match '^[0-9]{9}$'})
    if ($code.Count -ne 1) {throw ('numeric code not unique: ' + $code.Count)}
    Set-Content $result ('CODE '+$code[0]); exit 0
}
if ($Mode -eq 'pin') {
    $pin=[TrialWin]::Text(([TrialWin]::PasswordEdit($hwnd,$true))).Trim()
    if ($pin -notmatch '^[0-9]{6}$') {throw 'local pin unavailable'}
    Set-Content $result ('PIN '+$pin); exit 0
}
if ($Mode -eq 'numeric-direct') {
    if ($PeerCode -notmatch '^[0-9]{9}$') {throw 'invalid peer code'}
    if ($Pin -notmatch '^[0-9]{6}$') {throw 'invalid pin'}
    SetEdit ([TrialWin]::DeviceInput($hwnd)) $PeerCode
    SetEdit ([TrialWin]::PasswordEdit($hwnd,$false)) $Pin
    InvokeButton '7528,5BC6,7801,8FDE,63A5'
}
if ($Mode -eq 'focus-viewer') {
    . (Join-Path $Root 'trial_foreground.ps1')
    $viewPath=(Join-Path $Root 'viewer/ffdec_client.exe').Replace('/',[char]92)
    $vp=Get-Process ffdec_client -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $viewPath} | Select-Object -First 1
    if (-not $vp -or -not $vp.MainWindowHandle) {throw 'viewer missing'}
    $null=$vp.Handle
    if (-not [TrialForeground]::Activate($vp.MainWindowHandle, $vp.Id)) {throw 'viewer did not come to front'}
    Set-Content $result 'VIEWER_FOCUSED'; exit 0
}
if ($Mode -eq 'status') {
    $nodes=$win.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)
    $states=@($nodes | ForEach-Object {$_.Current.Name} | Where-Object {$_ -and $_ -notmatch '^[0-9]{1,9}$'})
    Set-Content -Encoding UTF8 $result ($states -join ' | '); exit 0
}
Set-Content $result ('OK '+$Mode+' pid='+$p.Id+' session='+$p.SessionId+' hwnd='+$hwnd)
} catch {Set-Content -Encoding UTF8 $result ('ERROR '+$_.Exception.Message); exit 1}
finally {
    if (Test-Path -LiteralPath $result) {
        if (Test-Path -LiteralPath $published) {[IO.File]::Replace($result,$published,$null)}
        else {[IO.File]::Move($result,$published)}
    }
}
