# Only used in interactive, isolated acceptance fixtures.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class TrialForeground {
    [StructLayout(LayoutKind.Sequential)] private struct Point { public int X,Y; }
    [StructLayout(LayoutKind.Sequential)] private struct Rect { public int L,T,R,B; }
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr h, out uint id);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr h, IntPtr insertAfter, int x, int y, int w, int he, uint flags);
    [DllImport("user32.dll")] private static extern int GetWindowLongW(IntPtr h, int index);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr h, out Rect r);
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr h, out Rect r);
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr h, ref Point p);
    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(Point p);
    [DllImport("user32.dll")] private static extern IntPtr SendMessageTimeout(IntPtr h,uint msg,IntPtr wp,IntPtr lp,uint flags,uint ms,out IntPtr rc);
    [DllImport("user32.dll")] private static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out Point p);
    [DllImport("user32.dll")] private static extern void mouse_event(uint flags,int x,int y,uint data,UIntPtr extra);
    [DllImport("user32.dll")] private static extern void keybd_event(byte key,byte scan,uint flags,UIntPtr extra);
    private static bool Owns(IntPtr h, int pid) {
        uint found; return h != IntPtr.Zero && GetWindowThreadProcessId(h,out found)!=0 && found==(uint)pid;
    }
    public static string FrontProcess() {
        uint id;
        if (GetWindowThreadProcessId(GetForegroundWindow(),out id)==0) return "none";
        try { return System.Diagnostics.Process.GetProcessById((int)id).ProcessName; }
        catch (ArgumentException) { return "exited"; }
    }
    public static string InspectTarget(IntPtr h) {
        Rect r;
        var p = new Point();
        bool hit = GetClientRect(h,out r);
        if (hit) { p.X=r.R/2; p.Y=r.B/2; hit=ClientToScreen(h,ref p); }
        uint pid = 0;
        if (hit) GetWindowThreadProcessId(WindowFromPoint(p),out pid);
        return "visible="+IsWindowVisible(h)+" iconic="+IsIconic(h)+" screen="+p.X+","+p.Y+" hitpid="+pid;
    }
    public static void ShowOwnTarget(IntPtr h, int pid) {
        if (Owns(h,pid) && !IsWindowVisible(h)) ShowWindow(h,5);
    }
    private static bool MoveWithin(IntPtr h, Point p) {
        Point actual;
        return WindowFromPoint(p)==h && SetCursorPos(p.X,p.Y) && GetCursorPos(out actual) &&
               actual.X==p.X && actual.Y==p.Y && WindowFromPoint(actual)==h;
    }
    private static void LeftClick() {
        mouse_event(2,0,0,0,UIntPtr.Zero);
        mouse_event(4,0,0,0,UIntPtr.Zero);
    }
    public static bool Activate(IntPtr h, int pid) {
        return ActivateFrom(h,pid,IntPtr.Zero);
    }
    public static bool ActivateFrom(IntPtr h, int pid, IntPtr from) {
        if (!Owns(h,pid) || !IsWindowVisible(h)) return false;
        IntPtr foreground=GetForegroundWindow();
        if (foreground==h) return true;
        if (from!=IntPtr.Zero && foreground!=from) return false;
        if (IsIconic(h)) ShowWindow(h,9);
        SetForegroundWindow(h);
        if (GetForegroundWindow()==h) return true;
        // User approved brief foreground use. Raise this exact fixture without activating,
        // then click only when the OS hit-test reports that fixture's inert title area.
        bool wasTopMost=(GetWindowLongW(h,-20)&8)!=0;
        if (!wasTopMost && !SetWindowPos(h,new IntPtr(-1),0,0,0,0,0x13)) return false;
        try {
            Rect r;
            if (!GetWindowRect(h,out r)) return false;
            // The custom title can have tabs across the middle; the leading
            // portion may be its only inert caption region.
            for (int x=r.L+16; x<r.L+(r.R-r.L)/2; x+=20) {
                for (int y=r.T+8; y<r.T+65 && y<r.B; y+=4) {
                    var p=new Point {X=x,Y=y};
                    IntPtr hit;
                    int xy=(p.X&0xffff)|((p.Y&0xffff)<<16);
                    if (WindowFromPoint(p)!=h || SendMessageTimeout(h,0x84,IntPtr.Zero,new IntPtr(xy),2,200,out hit)==IntPtr.Zero || hit.ToInt64()!=2) continue;
                    if ((from!=IntPtr.Zero && GetForegroundWindow()!=from) || !Owns(h,pid) || !MoveWithin(h,p)) return false;
                    if (from!=IntPtr.Zero && GetForegroundWindow()!=from) return false;
                    LeftClick();
                    System.Threading.Thread.Sleep(150);
                    return GetForegroundWindow()==h;
                }
            }
            return GetForegroundWindow()==h;
        }
        finally {if (!wasTopMost && Owns(h,pid)) SetWindowPos(h,new IntPtr(-2),0,0,0,0,0x13);}
    }
    public static bool ClickBlankTarget(IntPtr h, int pid) {
        Point p;
        if (!Owns(h,pid) || !IsWindowVisible(h) || !PointInside(h,out p) || !MoveWithin(h,p)) return false;
        LeftClick();
        return true;
    }
    private static bool PointInside(IntPtr h, out Point p) {
        Rect r;
        p=new Point();
        if (!GetClientRect(h,out r) || r.R<200 || r.B<160) return false;
        p.X=r.R/2; p.Y=r.B/2;
        return ClientToScreen(h,ref p) && WindowFromPoint(p)==h;
    }
    public static bool MoveToCenter(IntPtr h, int pid) {
        Point p;
        return Owns(h,pid) && GetForegroundWindow()==h && PointInside(h,out p) && MoveWithin(h,p);
    }
    public static bool CursorOn(IntPtr h) {
        Point p;
        return GetForegroundWindow()==h && GetCursorPos(out p) && WindowFromPoint(p)==h;
    }
    public static bool TestClickAndKey(IntPtr h, int pid) {
        if (!MoveToCenter(h,pid) || !CursorOn(h)) return false;
        LeftClick();
        if (GetForegroundWindow()!=h) return false;
        keybd_event(0x75,0,0,UIntPtr.Zero);
        keybd_event(0x75,0,2,UIntPtr.Zero);
        return true;
    }
}
'@
