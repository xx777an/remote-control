using System;
using System.Runtime.InteropServices;

static class HvFrameFixture {
    [DllImport("ws2_32.dll")] static extern int WSAStartup(ushort version, byte[] data);
    [DllImport("ws2_32.dll")] static extern int WSACleanup();
    [DllImport("ws2_32.dll")] static extern int WSAGetLastError();
    [DllImport("ws2_32.dll")] static extern IntPtr socket(int af, int type, int protocol);
    [DllImport("ws2_32.dll")] static extern int connect(IntPtr s, byte[] addr, int size);
    [DllImport("ws2_32.dll")] static extern int setsockopt(IntPtr s, int level, int name, ref int value, int size);
    [DllImport("ws2_32.dll")] static extern int send(IntPtr s, IntPtr data, int size, int flags);
    [DllImport("ws2_32.dll")] static extern int shutdown(IntPtr s, int how);
    [DllImport("ws2_32.dll")] static extern int closesocket(IntPtr s);
    static void Check(int rc, string name) { if (rc < 0) throw new InvalidOperationException(name+" WSA="+WSAGetLastError()); }
    static int Main(string[] args) {
        Guid service;
        if (args.Length != 1 || !Guid.TryParse(args[0],out service)) return 2;
        var frame=new byte[640*360*4];
        for(int i=0;i<frame.Length;i++) frame[i]=(byte)((i*31+7)%251);
        try { SendFrame(service,frame); Console.WriteLine("HV_FIXTURE_SENT"); return 0; }
        catch(Exception e) {Console.Error.WriteLine(e.Message);return 1;}
    }
    [DllImport("ws2_32.dll")] static extern int recv(IntPtr s, IntPtr data, int size, int flags);
    internal static void SendFrame(Guid service, byte[] frame, byte[] proof=null, Func<bool> eligible=null) {
        if (frame.Length!=640*360*4) throw new ArgumentException("Invalid frame length");
        if (WSAStartup(0x0202,new byte[512])!=0) throw new InvalidOperationException("WSAStartup");
        IntPtr s=new IntPtr(-1);
        try {
            s=socket(34,1,1);
            if(s.ToInt64()==-1) Check(-1,"socket");
            int ms=4000;
            Check(setsockopt(s,1,1,ref ms,4),"connect_timeout");
            Check(setsockopt(s,0xffff,0x1005,ref ms,4),"send_timeout");
            var address=new byte[36]; address[0]=34;
            new Guid("A42E7CDA-D03F-480C-9CC2-A4DE20ABB878").ToByteArray().CopyTo(address,4);
            service.ToByteArray().CopyTo(address,20);
            Check(connect(s,address,address.Length),"connect");
            if(proof!=null) {
                if(proof.Length!=32 || eligible==null) throw new ArgumentException("Invalid authorization");
                Check(setsockopt(s,0xffff,0x1006,ref ms,4),"recv_timeout");
                var supplied=new byte[32]; var auth=GCHandle.Alloc(supplied,GCHandleType.Pinned);
                try {
                    if(recv(s,auth.AddrOfPinnedObject(),32,8)!=32) throw new InvalidOperationException("Missing host proof");
                    int diff=0; for(int i=0;i<32;i++)diff|=proof[i]^supplied[i];
                    if(diff!=0 || !eligible()) throw new InvalidOperationException("Preview not authorized");
                } finally {Array.Clear(supplied,0,supplied.Length);auth.Free();}
            }
            var pin=GCHandle.Alloc(frame,GCHandleType.Pinned);
            try {
                for(int pos=0;pos<frame.Length;) {
                    int n=send(s,IntPtr.Add(pin.AddrOfPinnedObject(),pos),frame.Length-pos,0);
                    if(n<=0) { Check(n,"send"); throw new InvalidOperationException("send zero"); }
                    pos+=n;
                }
                Check(shutdown(s,1),"shutdown");
            } finally {pin.Free();}
        } finally {if(s.ToInt64()!=-1) closesocket(s); WSACleanup();}
    }
}
