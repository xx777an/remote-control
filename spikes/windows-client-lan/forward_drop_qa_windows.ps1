param([string]$Root,[ValidateSet('host','controller','close')][string]$Role,[int[]]$Video,[switch]$ExistingOnly)
$ErrorActionPreference='Stop'
if ($ExistingOnly -and $Role -ne 'host') {throw 'existing-window mode is host readback only'}
$Root=[IO.Path]::GetFullPath($Root)
$tag=Split-Path (Split-Path $Root -Parent) -Leaf
if ($tag -notmatch '^lan-[0-9a-f]{8}$' -or $Root -ine (Join-Path $env:LOCALAPPDATA "HermesRtcTrial/$tag/RemoteClientLanTrial").Replace('/',[char]92)) {throw 'outside scoped trial root'}
$parent=Join-Path $Root 'qa-forward-drop-shell'
$target=Join-Path $parent 'qa-forward-drop-target'
$source=Join-Path $Root 'qa-forward-drop-source'
$out=Join-Path $Root ('qa-results/drop-qa-'+$Role+'.json')
function Publish($value) {
    [IO.File]::WriteAllText($out+'.tmp',($value | ConvertTo-Json -Compress))
    [IO.File]::Move($out+'.tmp',$out)
}
try {
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class DropQa {
 [StructLayout(LayoutKind.Sequential)] public struct R {public int L,T,Rt,B;}
 [StructLayout(LayoutKind.Sequential)] public struct P {public int X,Y; public P(int x,int y){X=x;Y=y;}}
 [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr context);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h,out R r);
 [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h,out R r);
 [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h,ref P p);
 [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(P pt);
 [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h,uint flag);
 [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int ht,uint flags);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr FindWindowEx(IntPtr h,IntPtr previous,string cls,string title);
 [DllImport("user32.dll")] public static extern IntPtr OpenInputDesktop(uint f,bool inherit,uint access);
 [DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern bool GetUserObjectInformation(IntPtr h,int i,System.Text.StringBuilder dst,uint cb,out uint len);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
 public static uint Owner(IntPtr h){uint pid;if(GetWindowThreadProcessId(h,out pid)==0)throw new Exception("window owner unavailable");return pid;}
 public static bool Desktop() { var h=OpenInputDesktop(0,false,1); if(h==IntPtr.Zero) return false; try {uint n; var b=new System.Text.StringBuilder(64);return GetUserObjectInformation(h,2,b,128,out n)&&b.ToString()=="Default";}finally{CloseDesktop(h);} }
 public static bool Hit(IntPtr h,int x,int y){return h!=IntPtr.Zero&&IsWindowVisible(h)&&!IsIconic(h)&&GetAncestor(WindowFromPoint(new P(x,y)),2)==h;}
 public static int Tabs(IntPtr h){var bar=FindWindowEx(h,IntPtr.Zero,"RTCDisplayTabs",null);return bar!=IntPtr.Zero&&IsWindowVisible(bar)?Client(bar).B:0;}
 public static R Bounds(IntPtr h){R r;if(!GetWindowRect(h,out r)) throw new Exception("bounds");return r;}
 public static R Client(IntPtr h){R r;if(!GetClientRect(h,out r)) throw new Exception("client");return r;}
 public static P Origin(IntPtr h){var p=new P(0,0);if(!ClientToScreen(h,ref p)) throw new Exception("origin");return p;}
}
'@
if (![DropQa]::SetProcessDpiAwarenessContext([IntPtr](-4)) -and $Role -ne 'close') {throw 'physical DPI unavailable'}
if (![DropQa]::Desktop() -and $Role -ne 'close') {throw 'not on normal input desktop'}
$shell=New-Object -ComObject Shell.Application
function FindShell([string]$path) {
    foreach ($window in $shell.Windows()) {
        if (!$window.LocationURL) {continue}
        try {$url=[uri]$window.LocationURL; if ($url.IsFile -and $url.LocalPath.TrimEnd([char]92) -ieq $path -and $window.FullName -ieq (Join-Path $env:WINDIR 'explorer.exe')) {$window}} catch {}
    }
}
function AppProcess([string]$name,[string]$relative) {
    $path=(Join-Path $Root $relative).Replace('/',[char]92)
    @(Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object {$_.Path -ieq $path -and $_.MainWindowHandle -ne [IntPtr]::Zero})
}
function WaitShell([string]$path) {
    if (!(Test-Path -LiteralPath $path -PathType Container)) {throw 'fixture directory absent'}
    $found=@(FindShell $path)
    if ($found.Count -eq 0) {
        if ($ExistingOnly) {throw 'no existing dedicated Explorer target; refusing to open one'}
        Start-Process -FilePath (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList ('/n,"'+$path+'"')
        $until=[DateTime]::UtcNow.AddSeconds(9)
        do {Start-Sleep -Milliseconds 200; $found=@(FindShell $path)} until ($found.Count -gt 0 -or [DateTime]::UtcNow -gt $until)
    }
    if ($found.Count -ne 1) {throw 'Explorer trial window not unique'}
    return [IntPtr][int64]$found[0].HWND
}
function Place([IntPtr]$h,[int]$x,[int]$y,[int]$w,[int]$ht) {
    if (![DropQa]::SetWindowPos($h,[IntPtr]::Zero,$x,$y,$w,$ht,0x50)) {throw 'fixture placement refused'}
}
if ($Role -eq 'close') {
    foreach ($path in @($target,$parent,$source)) {foreach ($w in @(FindShell $path)) {$w.Quit()}}
    foreach ($p in @(AppProcess 'RemoteClientLanTrial' 'RemoteClientLanTrial.exe')) { [void]$p.CloseMainWindow() }
    $until=[DateTime]::UtcNow.AddSeconds(6)
    do {Start-Sleep -Milliseconds 200; $left=@(FindShell $target)+@(FindShell $parent)+@(FindShell $source)+@(AppProcess 'RemoteClientLanTrial' 'RemoteClientLanTrial.exe')} until ($left.Count -eq 0 -or [DateTime]::UtcNow -gt $until)
    Publish @{closed=($left.Count -eq 0)}
    exit 0
}
if ($Role -eq 'host') {
    $h=WaitShell $parent
    Push-Location $Root
    try {
        $dx=@(& (Join-Path $Root 'runtime/python.exe') -B -c "import sys; sys.path[:0]=['features','engine/tools']; from rtc_drop_session import physical_output_rect; print(*physical_output_rect(0))")
        if ($LASTEXITCODE -ne 0 -or $dx.Count -ne 1 -or $dx[0] -notmatch '^-?[0-9]+ -?[0-9]+ -?[0-9]+ -?[0-9]+$') {throw 'cannot determine physical output zero'}
    } finally {Pop-Location}
    $r=[int[]]($dx[0].Split(' ')); $width=$r[2]; $height=$r[3]
    if ($width -lt 990 -or $height -lt 700) {throw 'capture output unsuitable'}
    if (!$ExistingOnly) {
        Place $h ($r[0]+55) ($r[1]+55) ([Math]::Min(950,$width-110)) ([Math]::Min(650,$height-150))
        Start-Sleep -Milliseconds 1150
    }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $win=[Windows.Automation.AutomationElement]::FromHandle($h)
    $cond=New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::NameProperty,'qa-forward-drop-target')
    $own=@($win.FindAll([Windows.Automation.TreeScope]::Descendants,$cond) | Where-Object {!$_.Current.IsOffscreen -and $_.Current.BoundingRectangle.Width -ge 20 -and $_.Current.BoundingRectangle.Height -ge 15})
    if (!$own.Count) {throw 'target folder icon is not exposed'}
    $resolver=Join-Path $Root 'features/resolve.exe'
    $safe=@()
    $hits=0; $resolved=0
    foreach ($node in $own) {
        $b=$node.Current.BoundingRectangle
        foreach ($u in @(0.50,0.32,0.68)) {
            $x=[int]($b.Left+$u*$b.Width); $y=[int]($b.Top+0.5*$b.Height)
            $fx=$x-$r[0]; $fy=$y-$r[1]
            if ($fx -lt 0 -or $fx -ge $width -or $fy -lt 0 -or $fy -ge $height) {continue}
            if (![DropQa]::Hit($h,$x,$y)) {continue}
            $hits++
            $answer=@(& $resolver $x $y)
            if ($LASTEXITCODE -eq 0) {$resolved++}
            if ($LASTEXITCODE -eq 0 -and $answer.Count -eq 1 -and $answer[0] -ceq $target) {$safe+= ,@($fx,$fy)}
        }
    }
    if (!$safe.Count) {throw ("target icon unverified: candidates="+$own.Count+" hits="+$hits+" resolved="+$resolved+" matched="+$safe.Count)}
    # The exact stock resolver must match; the receiver will repeat that check
    # for the actual drop point. Prefer the first (center) match.
    $p=$safe[0]
    foreach($delta in @(@(4,0),@(-4,0),@(0,4),@(0,-4))) {
        $x=$r[0]+$p[0]+$delta[0]; $y=$r[1]+$p[1]+$delta[1]
        if (![DropQa]::Hit($h,$x,$y)) {continue}
        $answer=@(& $resolver $x $y)
        if ($LASTEXITCODE -eq 0 -and $answer.Count -eq 1 -and $answer[0] -ceq $target) {$safe+= ,@(($x-$r[0]),($y-$r[1]))}
    }
    Publish @{video=@($width,$height); point=$p; safeCount=$safe.Count}
    exit 0
}
$viewer=@(AppProcess 'ffdec_client' 'viewer/ffdec_client.exe')
if ($viewer.Count -ne 1 -or $Video.Count -ne 4) {throw 'one viewer and a verified host point required'}
$screen=[Windows.Forms.Screen]::PrimaryScreen.WorkingArea
if ($screen.Width -lt 1024 -or $screen.Height -lt 650) {throw 'controller needs room for two test windows'}
$h=WaitShell $source
$vh=$viewer[0].MainWindowHandle
$count=0
foreach($screen in @([Windows.Forms.Screen]::AllScreens | Sort-Object Primary -Descending)) {
    $area=$screen.WorkingArea
    if ($area.Width -lt 1024 -or $area.Height -lt 650) {continue}
    $left=[Math]::Max(390,[int]($area.Width*0.35))
    foreach ($bottom in @($false,$true)) {
        $height=if ($bottom) {[Math]::Min(600,$area.Height-72)} else {[Math]::Min(820,$area.Height-72)}
        $top=if ($bottom) { $area.Bottom-$height-22 } else { $area.Top+28 }
        Place $h ($area.Left+12) $top ($left-30) $height
        Place $vh ($area.Left+$left) $top ($area.Width-$left-14) $height
        Start-Sleep -Milliseconds 400
        $tab=[DropQa]::Tabs($vh)
        $client=[DropQa]::Client($vh); $origin=[DropQa]::Origin($vh)
        $k=[Math]::Min($client.Rt/[double]$Video[0],($client.B-$tab)/[double]$Video[1])
        $dw=[Math]::Floor($Video[0]*$k); $dh=[Math]::Floor($Video[1]*$k)
        $x=$origin.X+[int][Math]::Floor(($client.Rt-$dw)/2+$Video[2]*$k)
        $y=$origin.Y+[int][Math]::Floor(($client.B+$tab-$dh)/2+$Video[3]*$k)
        $src=[DropQa]::Bounds($h)
        $count++
        if (![DropQa]::Hit($vh,$x,$y) -or ![DropQa]::Hit($h,($src.L+30),($src.T+40))) {continue}
        break
    }
    if ([DropQa]::Hit($vh,$x,$y) -and [DropQa]::Hit($h,($src.L+30),($src.T+40))) {break}
}
if (!$count -or ![DropQa]::Hit($vh,$x,$y) -or ![DropQa]::Hit($h,($src.L+30),($src.T+40))) {throw ("both trial windows need an exposed test point on the same display; layouts="+$count)}
$aim=Join-Path $Root 'drop-aim.exe'
$image=Join-Path $Root 'viewer/ffdec_client.exe'
$aimOut=Join-Path $Root 'qa-results/drop-aim.out'
$aimErr=Join-Path $Root 'qa-results/drop-aim.err'
$xp=[DropQa]::Owner($h)
$process=Start-Process -FilePath $aim -ArgumentList @('"'+$image+'"',$viewer[0].Id,$x,$y,$xp) -NoNewWindow -Wait -PassThru -RedirectStandardOutput $aimOut -RedirectStandardError $aimErr
$proof=[IO.File]::ReadAllText($aimOut).Trim()
if ($process.ExitCode -ne 0 -or $proof -notlike 'DROP_AIM_READY *') {
    $reason=[IO.File]::ReadAllText($aimErr).Trim()
    throw ("viewer drop point not ready: rc="+$process.ExitCode+" "+$reason+" point="+$x+","+$y+" viewport="+$client.Rt+"x"+$client.B+" tabs="+$tab)
}
$src=[DropQa]::Bounds($h)
if (![DropQa]::Hit($h,($src.L+30),($src.T+40))) {throw 'source Explorer obscured'}
Publish @{aim=$proof; point=@($x,$y); viewer=$viewer[0].Id}
} catch {
    Publish @{error=$_.Exception.Message}
    exit 1
}
