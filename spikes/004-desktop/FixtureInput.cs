using System;
using System.Drawing;
using System.Runtime.InteropServices;

// Test-only: no caller-supplied key, button, screen coordinate, or other target.
public static class FixtureInput {
    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int X,Y; }
    [StructLayout(LayoutKind.Sequential)]
    private struct MOUSE { public int X,Y; public uint Data,Flags,Time; public UIntPtr Extra; }
    [StructLayout(LayoutKind.Sequential)]
    private struct KEY { public ushort Vk,Scan; public uint Flags,Time; public UIntPtr Extra; }
    [StructLayout(LayoutKind.Explicit)]
    private struct Payload { [FieldOffset(0)] public MOUSE Mouse; [FieldOffset(0)] public KEY Key; }
    [StructLayout(LayoutKind.Sequential)]
    private struct INPUT { public uint Type; public Payload Data; }
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] private static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();
    [DllImport("user32.dll", SetLastError=true)] private static extern uint SendInput(uint count, INPUT[] input, int size);
    private static bool IsDown(int key) { return (GetAsyncKeyState(key) & 0x8000)!=0; }
    public static bool CanSend(IntPtr target) {
        uint pid;
        return target!=IntPtr.Zero && GetForegroundWindow()==target &&
            GetWindowThreadProcessId(target,out pid)!=0 && pid==GetCurrentProcessId() &&
            !IsDown(1) && !IsDown(2) && !IsDown(0x10) && !IsDown(0x11) && !IsDown(0x12) && !IsDown(0x5B) && !IsDown(0x5C);
    }
    public static string Status(IntPtr target, Point center) {
        return "foreground=" + (target==GetForegroundWindow()) + " point=" + (target==WindowFromPoint(new POINT {X=center.X,Y=center.Y})) + " inputAllowed=" + CanSend(target);
    }
    private static bool SendPair(INPUT down, INPUT up) {
        int size=Marshal.SizeOf(typeof(INPUT));
        uint sent=SendInput(2,new INPUT[]{down,up},size);
        if(sent==1) SendInput(1,new INPUT[]{up},size);
        return sent==2;
    }
    public static bool Click(IntPtr target, Point center) {
        POINT at = new POINT { X=center.X,Y=center.Y };
        POINT old, now;
        if (!CanSend(target) || WindowFromPoint(at)!=target || !GetCursorPos(out old) || !SetCursorPos(at.X,at.Y)) return false;
        try {
            if (!GetCursorPos(out now) || now.X!=at.X || now.Y!=at.Y || !CanSend(target) || WindowFromPoint(at)!=target) return false;
            return SendPair(new INPUT {Data=new Payload {Mouse=new MOUSE {Flags=2}}},
                            new INPUT {Data=new Payload {Mouse=new MOUSE {Flags=4}}});
        } finally {
            if (GetCursorPos(out now) && now.X==at.X && now.Y==at.Y) SetCursorPos(old.X,old.Y);
        }
    }
    public static bool TypeFixtureChar(IntPtr target) {
        if (!CanSend(target)) return false;
        return SendPair(new INPUT {Type=1,Data=new Payload {Key=new KEY {Scan=0x4E2D,Flags=4}}},
                        new INPUT {Type=1,Data=new Payload {Key=new KEY {Scan=0x4E2D,Flags=6}}});
    }
}
