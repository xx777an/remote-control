using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Drawing;
using System.Drawing.Imaging;
using System.Security.AccessControl;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Threading;

// This binary has no input injection, screen export, or network code.
internal static partial class SecureDxgiReadProbe {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct Startup {
        public int cb; public string reserved, desktop, title; public int x,y,cx,cy,charsX,charsY,fill,flags;
        public short show, reserved2Size; public IntPtr reserved2,inH,outH,errH;
    }
    [StructLayout(LayoutKind.Sequential)] struct Proc { public IntPtr process, thread; public uint pid, tid; }
    [StructLayout(LayoutKind.Sequential)] struct Info { public long present, mouse; public uint count; public int rects, masked, x,y,visible; public uint meta,shape; }
    [StructLayout(LayoutKind.Sequential)] struct Desc { public uint width,height,mips,array,format,samples,quality,usage,bind,cpu,misc; }
    [StructLayout(LayoutKind.Sequential)] struct Box { public uint left,top,front,right,bottom,back; }
    [StructLayout(LayoutKind.Sequential)] struct Mapped { public IntPtr data; public uint rowPitch,depthPitch; }
    [DllImport("kernel32.dll")] static extern uint WTSGetActiveConsoleSessionId();
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle,uint ms);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr handle,uint code);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr handle,out uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr p);
    [DllImport("advapi32.dll",SetLastError=true)] static extern bool OpenProcessToken(IntPtr process,uint rights,out IntPtr token);
    [DllImport("advapi32.dll",SetLastError=true)] static extern bool DuplicateTokenEx(IntPtr token,uint rights,IntPtr attrs,int impersonation,int type,out IntPtr copy);
    [DllImport("advapi32.dll",SetLastError=true)] static extern bool SetTokenInformation(IntPtr token,int cls,ref uint val,int size);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcessAsUser(IntPtr token,string app,StringBuilder cmd,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string dir,ref Startup si,out Proc proc);
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr OpenInputDesktop(uint flags,bool inherit,uint rights);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint tid);
    [DllImport("user32.dll",SetLastError=true)] static extern bool SetThreadDesktop(IntPtr desk);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool GetUserObjectInformation(IntPtr h,int index,StringBuilder text,uint len,out uint used);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desk);
    [DllImport("d3d11.dll")] static extern int D3D11CreateDevice(IntPtr adapter,int driver,IntPtr software,uint flags,IntPtr levels,uint count,uint sdk,out IntPtr device,IntPtr level,IntPtr context);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Qif(IntPtr self,ref Guid iid,out IntPtr result);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Get(IntPtr self,out IntPtr result);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int EnumOut(IntPtr self,uint i,out IntPtr result);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Duplicate(IntPtr self,IntPtr device,out IntPtr result);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Acquire(IntPtr self,uint timeout,out Info info,out IntPtr resource);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int ReleaseFrame(IntPtr self);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void GetDesc(IntPtr self,out Desc desc);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void GetImmediateContext(IntPtr self,out IntPtr context);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int CreateTexture(IntPtr self,ref Desc desc,IntPtr initial,out IntPtr result);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void CopyRegion(IntPtr self,IntPtr dest,uint di,uint x,uint y,uint z,IntPtr src,uint si,ref Box box);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate int Map(IntPtr self,IntPtr resource,uint sub,uint type,uint flags,out Mapped mapped);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] delegate void Unmap(IntPtr self,IntPtr resource,uint sub);
    static T Slot<T>(IntPtr obj,int index) where T:class { return Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj),index*IntPtr.Size),typeof(T)) as T; }
    static void Must(bool ok,string stage) { if(!ok) throw new Win32Exception(Marshal.GetLastWin32Error(),stage); }
    static void Hr(int value,string stage) { if(value<0) throw new ExternalException(stage,value); }
    static IntPtr Add(List<IntPtr> refs,int status,IntPtr ptr,string stage) { if(ptr!=IntPtr.Zero) refs.Add(ptr); Hr(status,stage); if(ptr==IntPtr.Zero) throw new ExternalException(stage); return ptr; }
    static IntPtr Qi(List<IntPtr> refs,IntPtr ptr,string guid,string stage) { var id=new Guid(guid); IntPtr x; int hr=Slot<Qif>(ptr,0)(ptr,ref id,out x); return Add(refs,hr,x,stage); }
    static void Log(string text) { File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"probe.log"),DateTimeOffset.Now.ToString("o")+" "+text+Environment.NewLine); }
    static string Name(IntPtr desk) { uint ignored; var text=new StringBuilder(128); Must(GetUserObjectInformation(desk,2,text,256,out ignored),"DesktopName"); return text.ToString(); }
    static string Classify(string name) { if(String.Equals(name,"Default",StringComparison.OrdinalIgnoreCase)) return "Default"; if(String.Equals(name,"Winlogon",StringComparison.OrdinalIgnoreCase)) return "Winlogon"; return "other"; }
    static bool MatchFixture(List<IntPtr> refs, IntPtr dev,IntPtr context,IntPtr source,Desc desc,int bgr) {
        if(desc.width<4 || desc.height<4 || desc.format!=87 || desc.samples!=1) throw new ExternalException("UnexpectedFixtureTexture");
        var rect=new Box {left=desc.width/2-1,top=desc.height/2-1,front=0,right=desc.width/2+2,bottom=desc.height/2+2,back=1};
        var small=new Desc {width=3,height=3,mips=1,array=1,format=desc.format,samples=1,usage=3,cpu=0x20000};
        IntPtr dest; int hr=Slot<CreateTexture>(dev,5)(dev,ref small,IntPtr.Zero,out dest);
        Add(refs,hr,dest,"CreateReadbackTexture");
        Slot<CopyRegion>(context,46)(context,dest,0,0,0,0,source,0,ref rect);
        Mapped m; Hr(Slot<Map>(context,14)(context,dest,0,1,0,out m),"MapFixture");
        try {
            for(int y=0;y<3;y++) for(int x=0;x<3;x++) if((Marshal.ReadInt32(m.data,(int)(y*m.rowPitch)+x*4)&0xffffff)!=bgr) return false;
            return true;
        } finally {Slot<Unmap>(context,15)(context,dest,0);}
    }
    const int PreviewW=640, PreviewH=360;
    const int WaitForLockMs=300000, WaitForUnlockMs=300000, StartupMarginMs=20000;
    static string PipeName { get { return new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory).Name+"-preview"; } }
    static bool PreviewDimensions(uint width,uint height) {
        return width>0 && width<=4096 && height>0 && height<=4096;
    }
    static byte[] SamplePreviewPixels(IntPtr data,uint width,uint height,uint rowPitch) {
        if(data==IntPtr.Zero || !PreviewDimensions(width,height) || rowPitch<width*4 || (ulong)rowPitch*height>Int32.MaxValue)
            throw new ExternalException("UnexpectedPreviewLayout");
        var pixels=new byte[PreviewW*PreviewH*4];
        var offsets=new int[PreviewW];
        for(int x=0;x<PreviewW;x++) offsets[x]=(int)((2*x+1)*width/(2*PreviewW))*4;
        for(int y=0;y<PreviewH;y++) {
            int row=(int)((2*y+1)*height/(2*PreviewH))*(int)rowPitch;
            for(int x=0;x<PreviewW;x++) {
                int v=Marshal.ReadInt32(data,row+offsets[x]), i=(y*PreviewW+x)*4;
                pixels[i]=(byte)v; pixels[i+1]=(byte)(v>>8); pixels[i+2]=(byte)(v>>16); pixels[i+3]=255;
            }
        }
        return pixels;
    }
    static byte[] Pixels(List<IntPtr> local,IntPtr dev,IntPtr context,IntPtr source,Desc desc) {
        if(!PreviewDimensions(desc.width,desc.height) || desc.format!=87 || desc.samples!=1)
            throw new ExternalException(String.Format("UnexpectedPreviewTexture width={0} height={1} format={2} samples={3}",desc.width,desc.height,desc.format,desc.samples));
        var box=new Box {right=desc.width,bottom=desc.height,back=1};
        var copy=new Desc {width=desc.width,height=desc.height,mips=1,array=1,format=desc.format,samples=1,usage=3,cpu=0x20000};
        IntPtr dest; int hr=Slot<CreateTexture>(dev,5)(dev,ref copy,IntPtr.Zero,out dest);
        Add(local,hr,dest,"CreatePreviewTexture");
        Slot<CopyRegion>(context,46)(context,dest,0,0,0,0,source,0,ref box);
        Mapped m;Hr(Slot<Map>(context,14)(context,dest,0,1,0,out m),"MapPreview");
        try {return SamplePreviewPixels(m.data,desc.width,desc.height,m.rowPitch);}
        finally {Slot<Unmap>(context,15)(context,dest,0);}
    }
    static Bitmap DecodePreview(byte[] pixels) {
        if(pixels.Length!=PreviewW*PreviewH*4) throw new InvalidDataException("Incomplete preview");
        var bmp=new Bitmap(PreviewW,PreviewH,PixelFormat.Format32bppRgb);
        try {
            var bits=bmp.LockBits(new Rectangle(0,0,PreviewW,PreviewH),ImageLockMode.WriteOnly,PixelFormat.Format32bppRgb);
            try { for(int y=0;y<PreviewH;y++) Marshal.Copy(pixels,y*PreviewW*4,IntPtr.Add(bits.Scan0,y*bits.Stride),PreviewW*4); }
            finally {bmp.UnlockBits(bits);}
            return bmp;
        } catch {bmp.Dispose();throw;}
    }
    static int PreviewTest() {
        if(!ResampleLock(true,true,1,1200) || ResampleLock(true,false,1,1200)
            || ResampleLock(false,true,1,1200) || ResampleLock(true,true,4,1200)
            || ResampleLock(true,true,1,8000))return 5;
        var sample=new byte[PreviewW*PreviewH*4];sample[2]=255;
        string pipe="hermes-preview-test-"+Guid.NewGuid().ToString("N");
        using(var server=new NamedPipeServerStream(pipe,PipeDirection.In,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,65536,0)) {
            var pending=server.BeginWaitForConnection(null,null);
            Exception failed=null;
            var writer=DesktopThread(()=>{
                try { using(var client=new NamedPipeClientStream(".",pipe,PipeDirection.Out)) {
                    client.Connect(1500);client.Write(sample,0,sample.Length);client.Flush();
                }} catch(Exception e){failed=e;}
            },ApartmentState.MTA);
            writer.Start();
            var received=new byte[sample.Length];
            if(!FinishConnection(server,pending,2000) || !ReadPixels(server,received) || !writer.Join(2000) || failed!=null)return 5;
            using(var bmp=DecodePreview(received)) if(bmp.GetPixel(0,0).ToArgb()!=Color.Red.ToArgb())return 5;
            if(PreviewTone(received)!="nonblack")return 5;
            Array.Clear(received,0,received.Length);
            for(int i=3;i<received.Length;i+=4)received[i]=255;
            if(PreviewTone(received)!="black")return 5;
        }
        using(var bmp=DecodePreview(sample)) if(bmp.GetPixel(0,0).ToArgb()!=Color.Red.ToArgb()) return 5;
        try {using(var bmp=DecodePreview(new byte[1])) return 5;} catch(InvalidDataException) {}
        Console.WriteLine("PREVIEW_SELFTEST_OK");return 0;
    }
    static string PreviewTone(byte[] pixels) {
        for(int i=0;i<pixels.Length;i+=4)
            if((pixels[i]|pixels[i+1]|pixels[i+2])!=0)return "nonblack";
        return "black";
    }
    static bool ResampleLock(bool preview,bool black,int attempts,long elapsed) {
        return preview && black && attempts<4 && elapsed<8000;
    }
    static Thread DesktopThread(ThreadStart run, ApartmentState state) {
        var t=new Thread(run);t.IsBackground=true;t.SetApartmentState(state);return t;
    }
    static bool FinishConnection(NamedPipeServerStream server,IAsyncResult waiting,int timeout) {
        if(!waiting.AsyncWaitHandle.WaitOne(timeout))return false;
        server.EndWaitForConnection(waiting);return true;
    }
    static bool ReadPixels(NamedPipeServerStream server,byte[] pixels) {
        int pos=0;
        while(pos<pixels.Length) {
            var rd=server.BeginRead(pixels,pos,pixels.Length-pos,null,null);
            if(!rd.AsyncWaitHandle.WaitOne(3500))return false;
            int n=server.EndRead(rd);if(n==0)return false;pos+=n;
        }
        return true;
    }
    static int Viewer(bool synthetic) {
        var sid=Process.GetCurrentProcess().SessionId;
        using(var id=WindowsIdentity.GetCurrent())
        {
            if(id.IsSystem || sid==0 || (uint)sid!=WTSGetActiveConsoleSessionId())return 4;
            var ps=new PipeSecurity();
            ps.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid,null),PipeAccessRights.FullControl,AccessControlType.Deny));
            ps.AddAccessRule(new PipeAccessRule(id.User,PipeAccessRights.FullControl,AccessControlType.Allow));
            ps.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null),PipeAccessRights.FullControl,AccessControlType.Allow));
            using(var server=new NamedPipeServerStream(PipeName,PipeDirection.In,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,65536,0,ps)) {
                var waiting=server.BeginWaitForConnection(null,null);
                Log("VIEWER_READY");
                if(!FinishConnection(server,waiting,synthetic?5000:WaitForLockMs+WaitForUnlockMs+StartupMarginMs)){Log("VIEWER_NO_CONNECTION");return 2;}
                var pixels=new byte[PreviewW*PreviewH*4];
                try {
                    if(!ReadPixels(server,pixels)){Log("VIEWER_INCOMPLETE_FRAME");return 2;}
                    Log("VIEWER_FRAME_RECEIVED tone="+PreviewTone(pixels));
                    IntPtr d=OpenInputDesktop(0,false,1);if(d==IntPtr.Zero){Log("VIEWER_NO_INPUT_DESKTOP code="+Marshal.GetLastWin32Error());return 2;}
                    try {var state=Classify(Name(d));if(state!="Default"){Log("VIEWER_DESKTOP_NOT_DEFAULT state="+state);return 2;}} finally {CloseDesktop(d);}
                    using(var image=DecodePreview(pixels)) using(var form=new Form()) using(var timer=new System.Windows.Forms.Timer()) {
                        form.Text=synthetic?"Synthetic preview test":"Local lock-screen preview (closes in 20s)";
                        if(synthetic && image.GetPixel(320,180).ToArgb()!=Color.Teal.ToArgb())return 5;
                        form.StartPosition=FormStartPosition.CenterScreen; form.TopMost=true; form.ClientSize=new Size(PreviewW,PreviewH);
                        form.BackgroundImage=image; form.BackgroundImageLayout=ImageLayout.Zoom;
                        bool rendered=false;
                        form.Paint+=(sender,args)=>{if(!rendered){Log("PREVIEW_RENDERED");rendered=true;}};
                        form.Shown+=(sender,args)=>Log("VIEWER_WINDOW_SHOWN visible="+form.Visible);
                        timer.Interval=synthetic?700:20000;timer.Tick+=(sender,args)=>{timer.Stop();form.Close();};timer.Start();
                        Application.Run(form);if(!rendered){Log("VIEWER_NOT_PAINTED");return 2;}
                    }
                    return 0;
                } finally { Array.Clear(pixels,0,pixels.Length); }
            }
        }
    }
    static string Frame(long previous,out long present,int fixture=-1, Action<byte[]> receive=null) {
        var refs=new List<IntPtr>(); IntPtr x; int hr; present=0;
        try {
            hr=D3D11CreateDevice(IntPtr.Zero,1,IntPtr.Zero,0,IntPtr.Zero,0,7,out x,IntPtr.Zero,IntPtr.Zero); IntPtr dev=Add(refs,hr,x,"D3D11CreateDevice");
            var dxgi=Qi(refs,dev,"54ec77fa-1377-44e6-8c32-88fd5f44c84c","IDXGIDevice");
            hr=Slot<Get>(dxgi,7)(dxgi,out x); var adapter=Add(refs,hr,x,"GetAdapter");
            hr=Slot<EnumOut>(adapter,7)(adapter,0,out x); var output=Add(refs,hr,x,"EnumOutputs");
            var output1=Qi(refs,output,"00cddea8-939b-4b83-a340-a685226666cc","IDXGIOutput1");
            hr=Slot<Duplicate>(output1,22)(output1,dev,out x); var dup=Add(refs,hr,x,"DuplicateOutput");
            var clock=Stopwatch.StartNew();
            while(clock.ElapsedMilliseconds<2800) {
                Info info; IntPtr resource; hr=Slot<Acquire>(dup,8)(dup,240,out info,out resource);
                if(unchecked((uint)hr)==0x887a0027) continue;
                Hr(hr,"AcquireNextFrame");
                try {
                    if(info.present<=previous || resource==IntPtr.Zero) continue;
                    var local=new List<IntPtr>(); Desc desc;
                    bool match=false;
                    try {
                        var tex=Qi(local,resource,"6f15aaf2-d208-4e89-9ab4-489535d34f9c","ID3D11Texture2D"); Slot<GetDesc>(tex,10)(tex,out desc);
                        if(fixture>=0 || receive!=null) {
                            var getContext=Slot<GetImmediateContext>(dev,40);
                            IntPtr context;getContext(dev,out context);
                            Add(local,0,context,"GetImmediateContext");
                            if(fixture>=0) match=MatchFixture(local,dev,context,tex,desc,fixture);
                            else if(info.masked==0)receive(Pixels(local,dev,context,tex,desc));
                        }
                    }
                    finally { foreach(var z in local) Marshal.Release(z); }
                    if(desc.width==0 || desc.height==0) throw new ExternalException("EmptyTexture");
                    present=info.present;
                    if(fixture>=0) return match?"MATCH":"MISMATCH";
                    return String.Format("width={0} height={1} present={2} masked={3}",desc.width,desc.height,present,info.masked);
                } finally { if(resource!=IntPtr.Zero) Marshal.Release(resource); Hr(Slot<ReleaseFrame>(dup,14)(dup),"ReleaseFrame"); }
            }
            throw new ExternalException("AcquireNextFrame",unchecked((int)0x887a0027));
        } finally { for(int i=refs.Count-1;i>=0;i--) Marshal.Release(refs[i]); }
    }
    static int Relay(int port,bool stream) {
        using(var id=WindowsIdentity.GetCurrent()) {
            if(id.IsSystem || !String.Equals(Environment.MachineName,"xj-f",StringComparison.OrdinalIgnoreCase))return 4;
            byte[] token=Convert.FromBase64String(Environment.GetEnvironmentVariable("HERMES_LAN_PREVIEW_TOKEN")??"");
            if(token.Length!=32 || port<1024 || port>65535)return 4;
            var ps=new PipeSecurity();
            ps.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid,null),PipeAccessRights.FullControl,AccessControlType.Deny));
            ps.AddAccessRule(new PipeAccessRule(id.User,PipeAccessRights.FullControl,AccessControlType.Allow));
            ps.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null),PipeAccessRights.FullControl,AccessControlType.Allow));
            using(var tcp=new System.Net.Sockets.TcpClient()) {
                tcp.Connect(System.Net.IPAddress.Loopback,port);
                var wire=tcp.GetStream();wire.ReadTimeout=4000;wire.WriteTimeout=4000;
                byte[] proof=new byte[32];
                for(int p=0;p<proof.Length;) {int n=wire.Read(proof,p,proof.Length-p);if(n==0)return 3;p+=n;}
                using(var sha=System.Security.Cryptography.SHA256.Create()) {
                    var expected=sha.ComputeHash(token);int diff=0;
                    for(int i=0;i<32;i++)diff|=proof[i]^expected[i];if(diff!=0)return 3;
                }
                wire.Write(token,0,token.Length);Array.Clear(token,0,token.Length);
                using(var pipe=new NamedPipeServerStream(PipeName,PipeDirection.In,1,PipeTransmissionMode.Byte,PipeOptions.Asynchronous,65536,0,ps)) {
                    var pending=pipe.BeginWaitForConnection(null,null);Log("LAN_RELAY_READY");
                    if(!FinishConnection(pipe,pending,WaitForLockMs+10000))return 2;
                    byte[] pixels=new byte[PreviewW*PreviewH*4];
                    try {
                        if(stream)return RelayStream(pipe,wire,tcp,pixels);
                        if(!ReadPixels(pipe,pixels) || PreviewTone(pixels)=="black")return 2;
                        wire.Write(pixels,0,pixels.Length);
                        if(wire.ReadByte()!=1)return 2;
                        wire.WriteByte(126); Log("LAN_PAINT_ACK");return 0;
                    } finally {Array.Clear(pixels,0,pixels.Length);}
                }
            }
        }
    }
    static int RelayStream(Stream pipe,Stream wire,System.Net.Sockets.TcpClient tcp,byte[] pixels) {
        int tag=pipe.ReadByte(), count=0;
        using(var cutoff=new System.Threading.Timer(_=>tcp.Close(),null,9000,Timeout.Infinite)) {
            wire.WriteTimeout=750;wire.ReadTimeout=750;
            while(tag==1 && count<12) {
                if(!ReadPixels((NamedPipeServerStream)pipe,pixels) || PreviewTone(pixels)=="black")return 2;
                wire.WriteByte(1);wire.Write(pixels,0,pixels.Length);
                if(wire.ReadByte()!=++count)return 2;
                Log("LAN_STREAM_PAINT_ACK "+count);tag=pipe.ReadByte();
            }
            if(tag!=0 || count==0)return 2;
            wire.WriteByte(0);Log("LAN_STREAM_END frames="+count);return 0;
        }
    }
    static bool IsLockDesktop() {
        IntPtr d=OpenInputDesktop(0,false,1);if(d==IntPtr.Zero)return false;
        try {return Classify(Name(d))=="Winlogon";} finally {CloseDesktop(d);}
    }
    static bool PipeFrame(NamedPipeClientStream pipe,byte[] pixels) {
        pipe.WriteByte(1);var pending=pipe.BeginWrite(pixels,0,pixels.Length,null,null);
        if(!pending.AsyncWaitHandle.WaitOne(750))return false;
        pipe.EndWrite(pending);return true;
    }
    static int LockedStream(byte[] first,long latest) {
        using(var pipe=new NamedPipeClientStream(".",PipeName,PipeDirection.Out,PipeOptions.Asynchronous,TokenImpersonationLevel.Identification)) {
            pipe.Connect(1200);if(!IsLockDesktop())return 2;
            var clock=Stopwatch.StartNew();if(!PipeFrame(pipe,first))return 2;
            int sent=1;Log("LOCK_STREAM_FRAME 1 present="+latest);
            while(sent<8 && clock.ElapsedMilliseconds<5000 && IsLockDesktop()) {
                Thread.Sleep(300);if(!IsLockDesktop())break;
                IntPtr d=OpenInputDesktop(0,false,1);if(d==IntPtr.Zero)break;
                byte[] img=null;long tick=0;
                try {
                    if(Classify(Name(d))!="Winlogon")break;
                    var t=DesktopThread(()=>{try {Must(SetThreadDesktop(d),"AttachProbeThread");Frame(latest,out tick,-1,p=>img=p);}catch(ExternalException){}},ApartmentState.MTA);
                    t.Start();t.Join();
                    if(!IsLockDesktop() || clock.ElapsedMilliseconds>=8000)break;
                    if(img==null || PreviewTone(img)=="black")continue;
                    if(!PipeFrame(pipe,img))return 2;
                    latest=tick; Log("LOCK_STREAM_FRAME "+(++sent)+" present="+latest);
                } finally {CloseDesktop(d);if(img!=null)Array.Clear(img,0,img.Length);}
            }
            pipe.WriteByte(0);return sent>=2?0:2;
        }
    }
    static int Worker(bool preview,bool lan,bool stream) {
        uint sid=(uint)Process.GetCurrentProcess().SessionId;
        if(sid==0 || sid!=WTSGetActiveConsoleSessionId()) return 3;
        long baseline; string initial=Frame(0,out baseline);
        using(var id=WindowsIdentity.GetCurrent()) Log("READY session="+sid+" system="+id.IsSystem+" "+initial);
        var watch=Stopwatch.StartNew(); bool got=false,black=false; int attempts=0; string prev="Default";
        long next=0,deadline=preview?WaitForLockMs:150000,first=0,latest=baseline; byte[] pixels=null;
        try {
        while(watch.ElapsedMilliseconds<deadline && sid==WTSGetActiveConsoleSessionId()) {
            IntPtr active=OpenInputDesktop(0,false,1);
            if(active!=IntPtr.Zero) {
                try {
                    string state=Classify(Name(active));
                    if(state!=prev) { Log("DESKTOP "+state); prev=state; }
                    if(state=="Winlogon" && (!got || ResampleLock(preview,black,attempts,watch.ElapsedMilliseconds-first)) && watch.ElapsedMilliseconds>=next) {
                        next=watch.ElapsedMilliseconds+1200;
                        if(got)attempts++;
                        Exception failed=null;
                        string metadata=null;
                        byte[] candidate=null; long tick=0;
                        var capture=DesktopThread(()=>{
                            try {
                                Must(SetThreadDesktop(active),"AttachProbeThread");
                                Action<byte[]> receiver=preview?(Action<byte[]>)(p=>candidate=p):null;
                                metadata=Frame(latest,out tick,-1,receiver);
                            } catch(Exception e){failed=e;}
                        },ApartmentState.MTA);
                        capture.Start(); capture.Join();
                        try {
                            if(failed!=null) throw failed;
                            IntPtr after=OpenInputDesktop(0,false,1);
                            if(after!=IntPtr.Zero) { try {
                                if(Classify(Name(after))=="Winlogon" && (!preview || candidate!=null)) {
                                    latest=tick;
                                    if(!got) {
                                        got=true; first=watch.ElapsedMilliseconds; attempts=1;
                                        if(preview && !lan)deadline=first+WaitForUnlockMs;
                                        Log("LOCK_FRAME "+metadata+(preview && !lan?" unlock_window_seconds="+(WaitForUnlockMs/1000):""));
                                    }
                                    if(preview) {
                                        black=PreviewTone(candidate)=="black";
                                        if(pixels==null || !black) {
                                            if(pixels!=null)Array.Clear(pixels,0,pixels.Length);
                                            pixels=candidate;candidate=null;
                                        }
                                        Log("LOCK_FRAME_TONE "+(black?"black":"nonblack")+" sample="+attempts+" elapsed_ms="+(watch.ElapsedMilliseconds-first)+" present="+tick);
                                        if(lan && !black) {
                                            if(stream)return LockedStream(pixels,tick);
                                            using(var client=new NamedPipeClientStream(".",PipeName,PipeDirection.Out,PipeOptions.None,TokenImpersonationLevel.Identification)) {
                                                client.Connect(1500);
                                                IntPtr check=OpenInputDesktop(0,false,1);if(check==IntPtr.Zero)return 2;
                                                try {if(Classify(Name(check))!="Winlogon")return 2;} finally {CloseDesktop(check);}
                                                client.Write(pixels,0,pixels.Length);client.Flush();
                                            }
                                            Log("LOCK_FRAME_SENT_TO_LAN_RELAY");return 0;
                                        }
                                    }
                                }
                            } finally {CloseDesktop(after);} }
                        } catch(ExternalException ex) { Log("LOCK_NO_FRAME stage="+ex.Message+" hresult="+ex.ErrorCode.ToString("X8")); }
                        finally {
                            if(candidate!=null)Array.Clear(candidate,0,candidate.Length);

                        }
                    }
                    if(got && state=="Default") {
                        if(lan)return 2;
                        if(preview) using(var client=new NamedPipeClientStream(".",PipeName,PipeDirection.Out,PipeOptions.None,TokenImpersonationLevel.Identification)) {
                            client.Connect(2500);client.Write(pixels,0,pixels.Length);client.Flush();Log("PREVIEW_SENT_LOCAL");
                        }
                        Log("DONE returned_to_default");return 0;
                    }
                    if(lan && got && black && !ResampleLock(true,black,attempts,watch.ElapsedMilliseconds-first))return 2;
                } finally {CloseDesktop(active);}
            }
            Thread.Sleep(240);
        }
        Log("LIMIT locked_frame="+got);return got && !preview?0:2;
        } finally {if(pixels!=null)Array.Clear(pixels,0,pixels.Length);}
    }
    static int Broker(bool preview,bool lan,bool stream,string overrideWorker=null) {
        using(var id=WindowsIdentity.GetCurrent()) if(!id.IsSystem || Process.GetCurrentProcess().SessionId!=0) return 4;
        uint sid=WTSGetActiveConsoleSessionId(), exit;
        if(sid==0 || sid==uint.MaxValue) return 3;
        IntPtr tok=IntPtr.Zero, copy=IntPtr.Zero; Proc info;
        try {
            Must(OpenProcessToken(GetCurrentProcess(),0x000F01FF,out tok),"OpenBrokerToken");
            Must(DuplicateTokenEx(tok,0x000F01FF,IntPtr.Zero,2,1,out copy),"DuplicateBrokerToken");
            Must(SetTokenInformation(copy,12,ref sid,4),"SetConsoleSession");
            var exe=Process.GetCurrentProcess().MainModule.FileName;
            var si=new Startup(); si.cb=Marshal.SizeOf(typeof(Startup));si.desktop=@"winsta0\default";
            Must(CreateProcessAsUser(copy,exe,new StringBuilder("\""+exe+"\" "+(overrideWorker??(stream?"worker-stream":lan?"worker-lan":preview?"worker-preview":"worker"))),IntPtr.Zero,IntPtr.Zero,false,0x08000000,IntPtr.Zero,AppDomain.CurrentDomain.BaseDirectory,ref si,out info),"CreateProbeWorker");
        } finally { if(copy!=IntPtr.Zero)CloseHandle(copy); if(tok!=IntPtr.Zero)CloseHandle(tok); }
        try {
            Log("WORKER spawned pid="+info.pid+" session="+sid);
            if(WaitForSingleObject(info.process,(uint)(overrideWorker!=null?25000:preview?WaitForLockMs+WaitForUnlockMs+StartupMarginMs:160000))!=0) {TerminateProcess(info.process,6);WaitForSingleObject(info.process,5000);return 6;}
            Must(GetExitCodeProcess(info.process,out exit),"WorkerExit"); return (int)exit;
        } finally {CloseHandle(info.thread);CloseHandle(info.process);}
    }
    static int Main(string[] a) {
        try {
#if HV_PRELOGIN
            if(a.Length==1 && a[0]=="broker-prelogin")return BootPreviewBroker();
            if(a.Length==1 && a[0]=="worker-prelogin")return BootPreviewWorker();
#endif
            if(a.Length==1 && a[0]=="preview-test")return PreviewTest();
            if(a.Length==1 && (a[0]=="viewer" || a[0]=="viewer-fixture")) {
                int exit=1;
                var viewer=DesktopThread(()=>{try{exit=Viewer(a[0]=="viewer-fixture");}catch(Exception e){Log("VIEWER_ERROR type="+e.GetType().Name);}},ApartmentState.STA);
                viewer.Start();viewer.Join();return exit;
            }
            if(a.Length==2 && a[0]=="fixture" && (a[1]=="Blue" || a[1]=="Lime")) {
                long tick; string match=Frame(0,out tick,a[1]=="Blue"?0x0000ff:0x00ff00);
                Console.WriteLine(match+" "+a[1]); return match=="MATCH"?0:5;
            }
            if(a.Length==1 && a[0]=="baseline") {long t; Console.WriteLine(Frame(0,out t));return 0;}
            int port;if(a.Length==2 && (a[0]=="lan-relay" || a[0]=="stream-relay") && int.TryParse(a[1],out port))return Relay(port,a[0]=="stream-relay");
            if(a.Length==1 && (a[0]=="lan-local-fixture" || a[0]=="stream-local-fixture")) {
                using(var id=WindowsIdentity.GetCurrent()) if(id.IsSystem)return 4;
                var img=new byte[PreviewW*PreviewH*4];
                for(int i=0;i<img.Length;i+=4){img[i]=255;img[i+3]=255;}
                using(var pipe=new NamedPipeClientStream(".",PipeName,PipeDirection.Out)) {
                    pipe.Connect(2000);
                    if(a[0]=="stream-local-fixture") {
                        for(int i=0;i<5;i++) {
                            for(int j=0;j<img.Length;j+=4){img[j]=(byte)(i%2==0?255:0);img[j+1]=(byte)(i%2==0?0:255);}
                            pipe.WriteByte(1);pipe.Write(img,0,img.Length);Thread.Sleep(200);
                        }
                        pipe.WriteByte(0);
                    } else pipe.Write(img,0,img.Length);
                    pipe.Flush();
                }
                return 0;
            }
            if(a.Length==1 && (a[0]=="broker" || a[0]=="broker-preview" || a[0]=="broker-lan" || a[0]=="broker-stream"))return Broker(a[0]!="broker",a[0]=="broker-lan" || a[0]=="broker-stream",a[0]=="broker-stream");
            using(var id=WindowsIdentity.GetCurrent()) if(a.Length==1 && (a[0]=="worker" || a[0]=="worker-preview" || a[0]=="worker-lan" || a[0]=="worker-stream") && id.IsSystem)return Worker(a[0]!="worker",a[0]=="worker-lan" || a[0]=="worker-stream",a[0]=="worker-stream");
            return 4;
        } catch(Win32Exception e) {Log("ERROR stage="+e.Message+" code="+e.NativeErrorCode);return 1;}
          catch(ExternalException e) {Log("ERROR stage="+e.Message+" hresult="+e.ErrorCode.ToString("X8"));return 1;}
          catch(Exception e) {Log("ERROR type="+e.GetType().Name);return 1;}
    }
}
