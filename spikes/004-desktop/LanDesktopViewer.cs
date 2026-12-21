using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

// 147-side viewer for the authorized desktop session.
//  desktop-stream  : picture only, every key/mouse event is ignored.
//  desktop-control : picture plus real input forwarded to xj-f; an optional script.txt
//                    drives the same handlers with genuine OS events for a self-test.
// Decoded pixels are never written to disk; only metadata goes to viewer.log.
static class LanDesktopViewer {
    const int W=960,H=540,MAX_CHUNKS=1024,MAX_PAYLOAD=4*1024*1024;
    const byte END=126;
    const byte ACK=1,MOVE=0x10,BUTTON=0x11,WHEEL=0x12,KEY=0x20;
    static readonly HashSet<Keys> KeyOnly=new HashSet<Keys>{
        Keys.Back,Keys.Tab,Keys.Return,Keys.Escape,Keys.Left,Keys.Right,Keys.Up,Keys.Down,
        Keys.Home,Keys.End,Keys.PageUp,Keys.PageDown,Keys.Insert,Keys.Delete,Keys.Space,
        Keys.ShiftKey,Keys.LShiftKey,Keys.RShiftKey,Keys.ControlKey,Keys.LControlKey,Keys.RControlKey,
        Keys.Menu,Keys.LMenu,Keys.RMenu,Keys.LWin,Keys.RWin,Keys.Capital,
        Keys.F1,Keys.F2,Keys.F3,Keys.F4,Keys.F5,Keys.F6,Keys.F7,Keys.F8,Keys.F9,Keys.F10,Keys.F11,Keys.F12};
    [DllImport("user32.dll")] static extern int MapVirtualKey(int code,int mapType);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")] static extern void mouse_event(uint flags,uint dx,uint dy,uint data,UIntPtr extra);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    const uint LEFTDOWN=2,LEFTUP=4;
    static void Log(string s){File.AppendAllText("viewer.log",s+Environment.NewLine);}
    static void Read(Stream s,byte[] b,int offset,int count){
        for(int pos=offset;pos<offset+count;){
            int read=s.Read(b,pos,offset+count-pos);
            if(read==0)throw new EndOfStreamException();pos+=read;
        }
    }
    static uint U32(byte[] b,int o){return (uint)((b[o]<<24)|(b[o+1]<<16)|(b[o+2]<<8)|b[o+3]);}
    static int U16(byte[] b,int o){return (b[o]<<8)|b[o+1];}
    static Bitmap Decode(byte[] payload){
        using(var stream=new MemoryStream(payload,false)) using(var image=Image.FromStream(stream,false,false)) {
            if(image.Width<16||image.Height<16||image.Width>4096||image.Height>4096)throw new InvalidDataException("size");
            var copy=new Bitmap(image.Width,image.Height,PixelFormat.Format32bppRgb);
            try{using(var g=Graphics.FromImage(copy)){g.InterpolationMode=InterpolationMode.NearestNeighbor;g.DrawImageUnscaled(image,0,0);}return copy;}
            catch{copy.Dispose();throw;}
        }
    }
    static long Diff(Bitmap previous,Bitmap current){
        if(previous==null||previous.Width!=current.Width||previous.Height!=current.Height)return -1;
        long changed=0;
        for(int y=0;y<current.Height;y+=7) for(int x=0;x<current.Width;x+=7)
            if(previous.GetPixel(x,y).ToArgb()!=current.GetPixel(x,y).ToArgb())changed++;
        return changed;
    }
    static long Mean(Bitmap image){
        long total=0,count=0;
        for(int y=0;y<image.Height;y+=7) for(int x=0;x<image.Width;x+=7) {
            var c=image.GetPixel(x,y);total+=(c.R+c.G+c.B)/3;count++;
        }
        return count==0?-1:total/count;
    }
    [STAThread] static int Main(string[] args) {
        bool control=args.Length>=2&&args[1]=="desktop-control";
        bool stream=control||(args.Length==2&&args[1]=="desktop-stream");
        int port; if(!stream||!int.TryParse(args[0],out port)||port<49152||port>65535)return 4;
        int limitSeconds=70;
        if(args.Length==3&&(!int.TryParse(args[2],out limitSeconds)||limitSeconds<5||limitSeconds>600))return 4;
        if(Environment.MachineName.ToLowerInvariant()!="147kf-59"||Process.GetCurrentProcess().SessionId==0)return 4;
        var listener=new TcpListener(IPAddress.Loopback,port);listener.ExclusiveAddressUse=true;
        try {
            byte[] token=Convert.FromBase64String(File.ReadAllText("token.txt").Trim());
            File.Delete("token.txt");if(token.Length!=32)return 4;
            listener.Start(1);Log("READY session="+Process.GetCurrentProcess().SessionId);
            var wait=Stopwatch.StartNew();while(!listener.Pending()&&wait.ElapsedMilliseconds<15000)Thread.Sleep(25);
            if(!listener.Pending())return 2;
            using(var client=listener.AcceptTcpClient()) using(var s=client.GetStream()) using(var form=new Form()) {
                s.ReadTimeout=9000;s.WriteTimeout=5000;listener.Stop();
                byte[] digest;using(var hash=SHA256.Create())digest=hash.ComputeHash(token);
                s.Write(digest,0,digest.Length);
                var proof=new byte[32];Read(s,proof,0,32);
                int diff=0;for(int i=0;i<32;i++)diff|=token[i]^proof[i];
                if(diff!=0){Log("REJECT_TOKEN");return 3;}
                s.WriteByte(1);
                Array.Clear(token,0,token.Length);Array.Clear(proof,0,proof.Length);
                form.Text=control?"xj-f 远程桌面  |  键鼠可控  |  最长 60 秒":"xj-f 实时桌面  |  只读  |  最长 60 秒";
                form.StartPosition=FormStartPosition.CenterScreen;form.ClientSize=new Size(W,H);
                form.BackColor=Color.Navy;form.ShowInTaskbar=true;form.TopMost=true;form.KeyPreview=true;
                Bitmap bitmap=null;bool rendered=false,waitingPainted=false;
                int moves=0,clicks=0,keys=0;var lastMove=Stopwatch.StartNew();bool sendable=true;
                Action<int,int,int,int> sendKey=(vk,scan,ch,down)=>{
                    if(!control||!sendable)return;
                    try{s.WriteByte(KEY);s.Write(new byte[]{(byte)(vk>>8),(byte)vk,(byte)(scan>>8),(byte)scan,(byte)(ch>>8),(byte)ch,(byte)down},0,7);keys++;}
                    catch(Exception){sendable=false;}
                };
                Action<int,int> sendMove=(x,y)=>{
                    if(!control||!sendable||lastMove.ElapsedMilliseconds<15)return;
                    lastMove.Restart();
                    try{s.WriteByte(MOVE);s.Write(new byte[]{(byte)(x>>8),(byte)x,(byte)(y>>8),(byte)y},0,4);moves++;}
                    catch(Exception){sendable=false;}
                };
                form.MouseMove+=(sender,e)=>sendMove(e.X*W/Math.Max(1,form.ClientSize.Width),e.Y*H/Math.Max(1,form.ClientSize.Height));
                form.MouseDown+=(sender,e)=>{
                    if(!control||!sendable)return;
                    int number=e.Button==MouseButtons.Left?1:e.Button==MouseButtons.Middle?2:3;
                    try{s.WriteByte(BUTTON);s.Write(new byte[]{(byte)number,1},0,2);clicks++;}catch(Exception){sendable=false;}
                };
                form.MouseUp+=(sender,e)=>{
                    if(!control||!sendable)return;
                    int number=e.Button==MouseButtons.Left?1:e.Button==MouseButtons.Middle?2:3;
                    try{s.WriteByte(BUTTON);s.Write(new byte[]{(byte)number,0},0,2);}catch(Exception){sendable=false;}
                };
                form.MouseWheel+=(sender,e)=>{
                    if(!control||!sendable)return;
                    int delta=e.Delta;
                    try{s.WriteByte(WHEEL);s.Write(new byte[]{(byte)(delta>>8),(byte)delta},0,2);}catch(Exception){sendable=false;}
                };
                form.KeyDown+=(sender,e)=>{
                    if(!control||!KeyOnly.Contains(e.KeyCode))return;
                    sendKey((int)e.KeyCode,MapVirtualKey((int)e.KeyCode,0),0,1);e.Handled=true;e.SuppressKeyPress=true;
                };
                form.KeyUp+=(sender,e)=>{
                    if(!control||!KeyOnly.Contains(e.KeyCode))return;
                    sendKey((int)e.KeyCode,MapVirtualKey((int)e.KeyCode,0),0,0);e.Handled=true;e.SuppressKeyPress=true;
                };
                form.KeyPress+=(sender,e)=>{
                    if(!control||e.KeyChar<32)return;
                    sendKey(0,0,(int)e.KeyChar,1);e.Handled=true;
                };
                form.Paint+=(sender,e)=>{
                    if(bitmap!=null){e.Graphics.InterpolationMode=InterpolationMode.NearestNeighbor;e.Graphics.DrawImageUnscaled(bitmap,0,0);rendered=true;}
                    else{
                        TextRenderer.DrawText(e.Graphics,"147  |  Waiting for xj-f desktop",form.Font,form.ClientRectangle,Color.White,
                            TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter);
                        waitingPainted=true;
                    }
                };
                try{
                    form.Show();form.Update();Application.DoEvents();
                    if(!form.Visible||!waitingPainted)return 5;
                    Log("WAITING_WINDOW_PAINTED");
                    var clock=Stopwatch.StartNew();var header=new byte[14];int frames=0;long drift=0;
                    bool scripted=false;string script=File.Exists("script.txt")?File.ReadAllText("script.txt"):null;
                    while(frames<limitSeconds*6&&clock.Elapsed.TotalSeconds<limitSeconds){
                        int first=s.ReadByte();if(first<0)throw new EndOfStreamException();
                        if(first==END){Log("END_MARKER");break;}
                        if(first!=83)return 6;
                        header[0]=(byte)first;Read(s,header,1,13);
                        if(header[1]!=67||header[2]!=82||header[3]!=50||U16(header,8)!=0)return 6;
                        uint frameId=U32(header,4);int count=U16(header,10);
                        if(count==0||count>MAX_CHUNKS)return 6;
                        var payload=new MemoryStream();
                        for(int index=0;index<count;index++){
                            if(index>0){
                                int next=s.ReadByte();if(next<0)throw new EndOfStreamException();
                                if(next!=83)return 6;
                                header[0]=(byte)next;Read(s,header,1,13);
                                if(header[1]!=67||header[2]!=82||header[3]!=50)return 6;
                                if(U32(header,4)!=frameId||U16(header,8)!=index||U16(header,10)!=count)return 6;
                            }
                            int length=U16(header,12);
                            if(length==0||length>12288)return 6;
                            var chunk=new byte[length];
                            Read(s,chunk,0,length);
                            payload.Write(chunk,0,length);
                            Array.Clear(chunk,0,chunk.Length);
                        }
                        if(payload.Length>MAX_PAYLOAD)return 6;
                        var raw=payload.ToArray();payload.Dispose();
                        var fresh=Decode(raw);
                        drift=Diff(bitmap,fresh);var mean=Mean(fresh);
                        var previous=bitmap;bitmap=fresh;rendered=false;
                        if(previous!=null)previous.Dispose();
                        form.Invalidate();form.Update();Application.DoEvents();
                        if(!form.Visible||!rendered)return 5;
                        frames++;
                        string sha;using(var hash=SHA256.Create()){var h=hash.ComputeHash(raw);var sb=new StringBuilder();for(int i=0;i<6;i++)sb.Append(h[i].ToString("x2"));sha=sb.ToString();}
                        Log("PAINT_DESKTOP "+frameId+" "+fresh.Width+"x"+fresh.Height+" "+raw.Length+"B sha="+sha+" diff="+drift+" mean="+mean);
                        s.WriteByte(ACK);s.WriteByte((byte)(frameId&0xFF));
                        if(control&&!scripted&&script!=null&&frames==2){
                            scripted=true;Log("SCRIPT_START");
                            var scriptClock=Stopwatch.StartNew();
                            foreach(var line in script.Split('\n')){
                                var text=line.Trim();if(text.Length==0||text.StartsWith("#"))continue;
                                var parts=text.Split(new[]{' '},3);
                                if(parts[0]=="move"&&parts.Length==3){
                                    int maxX=form.ClientSize.Width-1,maxY=form.ClientSize.Height-1;
                                    int x=Math.Min(maxX,Math.Max(0,int.Parse(parts[1]))),y=Math.Min(maxY,Math.Max(0,int.Parse(parts[2])));
                                    SetCursorPos(form.PointToScreen(new Point(x,y)).X,form.PointToScreen(new Point(x,y)).Y);
                                    Application.DoEvents();Thread.Sleep(120);
                                } else if(parts[0]=="click"){
                                    mouse_event(LEFTDOWN,0,0,0,UIntPtr.Zero);Application.DoEvents();Thread.Sleep(60);
                                    mouse_event(LEFTUP,0,0,0,UIntPtr.Zero);Application.DoEvents();Thread.Sleep(120);
                                } else if(parts[0]=="type"&&parts.Length>=2){
                                    SetForegroundWindow(form.Handle);form.Activate();Application.DoEvents();
                                    var escaped=parts[1].Replace("{","{{").Replace("}","}}").Replace("+","{+}")
                                        .Replace("^","{^}").Replace("%","{%}").Replace("~","{~}").Replace("(","{(}").Replace(")","{)}");
                                    SendKeys.SendWait(escaped);
                                    Application.DoEvents();Thread.Sleep(200);
                                } else if(parts[0]=="sleep"&&parts.Length==2){
                                    Thread.Sleep(int.Parse(parts[1]));
                                }
                            }
                            Log("SCRIPT_DONE ms="+scriptClock.ElapsedMilliseconds+" moves="+moves+" clicks="+clicks+" keys="+keys);
                        }
                    }
                    if(clock.Elapsed.TotalSeconds>=limitSeconds)Log("DEADLINE");
                    if(form.Visible)form.Close();
                    if(!form.Visible)Log("STREAM_WINDOW_CLOSED");
                    Log("DONE frames="+frames+" moves="+moves+" clicks="+clicks+" keys="+keys);
                    return 0;
                }catch(EndOfStreamException){Log("STREAM_DISCONNECTED");return 8;}
                finally{if(bitmap!=null)bitmap.Dispose();}
            }
        }catch(Exception e){Log("ERROR "+e.GetType().Name);return 1;}
        finally{listener.Stop();}
    }
}
