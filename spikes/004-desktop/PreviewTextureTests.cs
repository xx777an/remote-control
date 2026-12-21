using System;
using System.Reflection;
using System.Runtime.InteropServices;

static class PreviewTextureTests {
    static readonly MethodInfo Sample=typeof(SecureDxgiReadProbe).GetMethod("SamplePreviewPixels",BindingFlags.Static|BindingFlags.NonPublic);
    static void Require(bool b,string msg) {if(!b)throw new Exception(msg);}
    static byte[] Run(IntPtr m,uint w,uint h,uint stride) {return (byte[])Sample.Invoke(null,new object[]{m,w,h,stride});}
    static void Reject(IntPtr m,uint w,uint h,uint stride) {
        try {Run(m,w,h,stride);throw new Exception("invalid layout accepted");}
        catch(TargetInvocationException e){Require(e.InnerException is ExternalException,"unexpected failure");}
    }
    static void Check(uint w,uint h) {
        uint stride=w*4+24;
        byte[] source=new byte[stride*h];
        for(uint y=0;y<h;y++) for(uint x=0;x<w;x++) {
            uint i=y*stride+x*4; source[i]=(byte)(x%251);source[i+1]=(byte)(y%251);source[i+2]=73;
        }
        IntPtr m=Marshal.AllocHGlobal(source.Length);
        try {
            Marshal.Copy(source,0,m,source.Length);
            byte[] o=Run(m,w,h,stride);Require(o.Length==640*360*4,"frame size");
            foreach(int y in new[]{0,179,359}) foreach(int x in new[]{0,319,639}) {
                int i=(y*640+x)*4;
                Require(o[i]==((2*x+1)*w/1280)%251 && o[i+1]==((2*y+1)*h/720)%251 && o[i+2]==73 && o[i+3]==255,"wrong sample");
            }
            Reject(m,w,h,w*4-1);Reject(m,0,h,stride);Reject(m,4097,h,stride);Reject(IntPtr.Zero,w,h,stride);
        } finally {Marshal.FreeHGlobal(m);}
    }
    static int Main(){if(Sample==null){Console.WriteLine("Dynamic mapped texture sampler missing");return 2;}Check(1920,1080);Check(1024,768);Check(1280,720);Check(320,200);Console.WriteLine("PREVIEW_TEXTURE_TEST_PASS");return 0;}
}
