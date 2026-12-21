using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Threading;

internal static partial class SecureDxgiReadProbe {
    [DllImport("wtsapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool WTSQuerySessionInformation(IntPtr server,uint session,int kind,out IntPtr data,out uint size);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr data);
    static bool NoConsoleUser(uint sid) {
        if(sid==0 || sid==uint.MaxValue || sid!=WTSGetActiveConsoleSessionId()) return false;
        IntPtr data;uint size;
        if(!WTSQuerySessionInformation(IntPtr.Zero,sid,5,out data,out size)) return false;
        try {return data!=IntPtr.Zero && size>=2 && Marshal.ReadInt16(data)==0;}
        finally {if(data!=IntPtr.Zero)WTSFreeMemory(data);}
    }
    static bool BootGuard(int session) {
        if(String.Equals(Environment.MachineName,"xj-f",StringComparison.OrdinalIgnoreCase))return false;
        using(var id=WindowsIdentity.GetCurrent())return id.IsSystem && Process.GetCurrentProcess().SessionId==session;
    }
    static int BootPreviewBroker() {
        if(!BootGuard(0))return 4;
        var window=Stopwatch.StartNew();
        while(window.ElapsedMilliseconds<15000) {
            if(NoConsoleUser(WTSGetActiveConsoleSessionId()))return Broker(false,false,false,"worker-prelogin");
            Thread.Sleep(250);
        }
        Log("PRELOGIN_NO_EMPTY_CONSOLE");return 2;
    }
    static int BootPreviewWorker() {
        int session=Process.GetCurrentProcess().SessionId;
        if(session<=0 || !BootGuard(session))return 4;
        uint sid=(uint)session;
        var path=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"armed.txt");
        string[] config=File.ReadAllLines(path);
        File.Delete(path); // Single-use, including failures and later boots.
        Guid service;
        if(config.Length!=3 || !Guid.TryParse(config[0],out service))return 4;
        DateTimeOffset until;
        if(!DateTimeOffset.TryParseExact(config[2],"o",CultureInfo.InvariantCulture,DateTimeStyles.None,out until))return 4;
        if(until<=DateTimeOffset.UtcNow || until>DateTimeOffset.UtcNow.AddMinutes(15))return 4;
        var proof=Convert.FromBase64String(config[1]); config[1]=null;
        try {
            if(proof.Length!=32)return 4;
            var watch=Stopwatch.StartNew();long latest=0;
            while(watch.ElapsedMilliseconds<16000 && DateTimeOffset.UtcNow<until && NoConsoleUser(sid)) {
                var desktop=OpenInputDesktop(0,false,1);
                byte[] pixels=null;Exception failed=null;
                try {
                    if(desktop!=IntPtr.Zero && Classify(Name(desktop))=="Winlogon") {
                        var worker=DesktopThread(()=>{
                            try {Must(SetThreadDesktop(desktop),"AttachPrelogin"); long next; Frame(latest,out next,-1,p=>pixels=p);latest=next;}
                            catch(Exception e){failed=e;}
                        },ApartmentState.MTA);
                        worker.Start();worker.Join();
                        if(failed is ExternalException) Log("PRELOGIN_FRAME_ERROR "+failed.Message);
                        else if(failed!=null) throw failed;
                        else if(pixels!=null && PreviewTone(pixels)!="black" && NoConsoleUser(sid) && IsLockDesktop()) {
                            HvFrameFixture.SendFrame(service,pixels,proof,()=>DateTimeOffset.UtcNow<until && NoConsoleUser(sid) && IsLockDesktop());
                            Log("PRELOGIN_SINGLE_FRAME_SENT console_session="+sid);return 0;
                        }
                    }
                } finally {if(desktop!=IntPtr.Zero)CloseDesktop(desktop);if(pixels!=null)Array.Clear(pixels,0,pixels.Length);}
                Thread.Sleep(400);
            }
            Log("PRELOGIN_NO_ELIGIBLE_FRAME");return 2;
        } finally {Array.Clear(proof,0,proof.Length);}
    }
}
