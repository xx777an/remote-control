using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

// Default fixture rejects unexpected pixels; live-once is an explicit separate diagnostic.
static class LanFixtureViewer {
    const int W=640,H=360;
    static void Log(string s) { File.AppendAllText("viewer.log",s+Environment.NewLine); }
    static void Read(Stream s,byte[] b) {
        for(int pos=0;pos<b.Length;) {
            int read=s.Read(b,pos,b.Length-pos);
            if(read==0)throw new EndOfStreamException(); pos+=read;
        }
    }
    static Bitmap Decode(byte[] b,bool green,bool live) {
        if(!live)
        for(int i=0;i<b.Length;i+=4)
            if(b[i]!=(green?0:255) || b[i+1]!=(green?255:0) || b[i+2]!=0 || b[i+3]!=255)
                throw new InvalidDataException();
        var bmp=new Bitmap(W,H,PixelFormat.Format32bppRgb);
        try {
            var bits=bmp.LockBits(new Rectangle(0,0,W,H),ImageLockMode.WriteOnly,PixelFormat.Format32bppRgb);
            try { for(int y=0;y<H;y++) Marshal.Copy(b,y*W*4,IntPtr.Add(bits.Scan0,y*bits.Stride),W*4); }
            finally {bmp.UnlockBits(bits);}
            if(!live && bmp.GetPixel(W/2,H/2).ToArgb()!=(green?Color.Lime:Color.Blue).ToArgb())throw new InvalidDataException();
            return bmp;
        } catch {bmp.Dispose();throw;}
    }
    static int WaitForFirstCommand(NetworkStream s,Form form) {
        byte[] tag=new byte[1];
        var clock=Stopwatch.StartNew();
        var read=s.BeginRead(tag,0,1,null,null);
        while(!read.IsCompleted && form.Visible && clock.ElapsedMilliseconds<315000) {
            Application.DoEvents();Thread.Sleep(20);
        }
        if(!form.Visible || !read.IsCompleted)throw new EndOfStreamException();
        return s.EndRead(read)==1?tag[0]:-1;
    }
    [STAThread] static int Main(string[] args) {
        bool live=args.Length==2 && args[1]=="live-once";
        bool liveStream=args.Length==2 && args[1]=="live-stream";
        bool stream=liveStream || (args.Length==2 && args[1]=="stream-fixture");
        int port; if((!live && !stream && args.Length!=1) || !int.TryParse(args[0],out port) || port<49152 || port>65535)return 4;
        if(Environment.MachineName.ToLowerInvariant()!="147kf-59" || Process.GetCurrentProcess().SessionId==0)return 4;
        var listener=new TcpListener(IPAddress.Loopback,port); listener.ExclusiveAddressUse=true;
        try {
            byte[] token=Convert.FromBase64String(File.ReadAllText("token.txt").Trim());
            File.Delete("token.txt"); if(token.Length!=32)return 4;
            listener.Start(1);Log("READY session="+Process.GetCurrentProcess().SessionId);
            var clock=Stopwatch.StartNew();while(!listener.Pending()&&clock.ElapsedMilliseconds<10000)Thread.Sleep(25);
            if(!listener.Pending())return 2;
            using(var c=listener.AcceptTcpClient()) using(var s=c.GetStream()) using(var form=new Form()) {
                s.ReadTimeout=3500;s.WriteTimeout=2500; listener.Stop();
                if(live || liveStream)using(var hash=SHA256.Create()) {
                    var digest=hash.ComputeHash(token);s.Write(digest,0,digest.Length);
                }
                var proof=new byte[32]; Read(s,proof);int diff=0;for(int i=0;i<32;i++)diff|=token[i]^proof[i];if(diff!=0){Log("REJECT_TOKEN");return 3;}
                if(!live && !liveStream)s.Write(token,0,token.Length);
                Array.Clear(token,0,token.Length);Array.Clear(proof,0,proof.Length);
                if(live || liveStream)s.ReadTimeout=315000;
                form.Text=liveStream?"xj-f lock-screen preview - read only":live?"xj-f lock-screen preview - one frame":"147 LAN preview - synthetic test";
                form.StartPosition=FormStartPosition.CenterScreen;form.ShowInTaskbar=false;form.ClientSize=new Size(W,H);
                var pixels=new byte[W*H*4]; bool rendered=false, waitingPainted=false;Bitmap bmp=null;
                if(liveStream){form.TopMost=true;form.BackColor=Color.Navy;form.ShowInTaskbar=true;}
                form.Paint+=(sender,e)=>{
                    if(bmp!=null){e.Graphics.DrawImageUnscaled(bmp,0,0);rendered=true;}
                    else if(liveStream){
                        TextRenderer.DrawText(e.Graphics,"147  |  Waiting for xj-f",form.Font,form.ClientRectangle,Color.White,
                            TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter);
                        waitingPainted=true;
                    }
                };
                try {
                    if(liveStream){
                        form.Show();form.Update();Application.DoEvents();
                        if(!form.Visible || !waitingPainted)return 5;
                        Log("WAITING_WINDOW_PAINTED");
                    }
                    int stage=0;
                    for(;stage<(live?1:stream?12:2);stage++) {
                        if(liveStream) {int command=stage==0?WaitForFirstCommand(s,form):s.ReadByte();if(command==0 && stage>0)break;if(command==-1)throw new EndOfStreamException();if(command!=1)return 6;s.ReadTimeout=3500;}
                        Read(s,pixels); var image=Decode(pixels,stage%2==1,live || liveStream);
                        if(bmp!=null)bmp.Dispose();bmp=image;rendered=false;
                        if(stage==0 && !liveStream)form.Show();form.Invalidate();form.Update();Application.DoEvents();
                        if(!form.Visible || !rendered)return 5;
                        Log(live?"PAINT_LIVE_ONCE":stream?"PAINT_STREAM "+(stage+1):stage==0?"PAINT_BLUE":"PAINT_GREEN");s.WriteByte((byte)(stage+1));
                    }
                    if(liveStream && stage==12 && s.ReadByte()!=0)return 6;
                    if(!liveStream){s.ReadTimeout=3000;if(s.ReadByte()!=126)return 6;}
                    if(live)using(var timer=new System.Windows.Forms.Timer()) {
                        timer.Interval=20000;timer.Tick+=(sender,e)=>form.Close();timer.Start();
                        while(form.Visible){Application.DoEvents();Thread.Sleep(25);}
                    }
                    Log("DONE"); return 0;
                } catch(EndOfStreamException) { if(!stream)throw;Log("STREAM_DISCONNECTED");return 8; }
                finally {
                    if(stream) {
                        if(form.Visible)form.Close();
                        if(!form.Visible)Log("STREAM_WINDOW_CLOSED");
                    }
                    Array.Clear(pixels,0,pixels.Length); if(bmp!=null)bmp.Dispose();
                }
            }
        } catch(Exception e) {Log("ERROR "+e.GetType().Name); return 1;}
        finally { listener.Stop(); }
    }
}
