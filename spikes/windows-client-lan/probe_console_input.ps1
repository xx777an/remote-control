param([string]$Result)
$ErrorActionPreference='Stop'
try {
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class ConsoleInputProbe {
    [DllImport("user32.dll", SetLastError=true)] static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint access);
    [DllImport("user32.dll", CharSet=CharSet.Unicode, SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr h,int index,StringBuilder text,uint size,out uint needed);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint id);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
    [DllImport("wtsapi32.dll", EntryPoint="WTSQuerySessionInformationW", SetLastError=true)] static extern bool Query(IntPtr server,int id,int type,out IntPtr p,out int bytes);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
    public static string SessionFlags(int id) {
        IntPtr p; int n;
        if(!Query(IntPtr.Zero,id,25,out p,out n)) return "error-"+Marshal.GetLastWin32Error();
        try {
            if(n<20 || Marshal.ReadInt32(p)!=1) return "unsupported";
            int offset=Marshal.ReadInt32(p,8)==id ? 8 : 4;
            if(Marshal.ReadInt32(p,offset)!=id) return "unknown";
            return Marshal.ReadInt32(p,offset+8).ToString();
        } finally {WTSFreeMemory(p);}
    }
    static string Name(IntPtr h) {
        if(h==IntPtr.Zero) return "unavailable-"+Marshal.GetLastWin32Error();
        var b=new StringBuilder(128); uint n;
        if(!GetUserObjectInformation(h,2,b,256,out n)) return "unavailable-"+Marshal.GetLastWin32Error();
        return b.ToString();
    }
    public static string Inspect() {
        var own=Name(GetThreadDesktop(GetCurrentThreadId()));
        var h=OpenInputDesktop(0,false,1);
        var input=Name(h);
        if(h!=IntPtr.Zero) CloseDesktop(h);
        return "threadDesktop="+own+" inputDesktop="+input+" foregroundPresent="+(GetForegroundWindow()!=IntPtr.Zero);
    }
}
'@
$session=(Get-Process -Id $PID).SessionId
$logon=@(Get-Process LogonUI -ErrorAction SilentlyContinue | Where-Object {$_.SessionId -eq $session}).Count
Set-Content -Encoding ascii -LiteralPath $Result ("session=$session console="+[ConsoleInputProbe]::WTSGetActiveConsoleSessionId()+" flags="+[ConsoleInputProbe]::SessionFlags($session)+" logonUI=$logon "+[ConsoleInputProbe]::Inspect())
} catch {Set-Content -Encoding ascii -LiteralPath $Result ('ERROR '+$_.Exception.Message); exit 1}
