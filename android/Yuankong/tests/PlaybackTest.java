package cn.xjann.remote;
import java.io.*;
import java.nio.*;
public final class PlaybackTest {
    static int checks;
    static void check(boolean ok){if(!ok)throw new AssertionError("check "+checks);checks++;}
    static DataInputStream stream(int size,boolean stamped,int extra){
        ByteBuffer b=ByteBuffer.allocate((stamped?28:12)+extra).order(ByteOrder.LITTLE_ENDIAN);
        b.putInt(size|(stamped?Integer.MIN_VALUE:0)).putLong(1234);
        if(stamped)b.putLong(2100).putLong(700);
        return new DataInputStream(new ByteArrayInputStream(b.array()));
    }
    public static void main(String[] args)throws Exception {
        MainActivity.VideoPacket p=new MainActivity.VideoPacket();
        p.read(stream(10,true,10)); byte[] first=p.data;
        check(p.pts==1234 && p.cap==2100 && p.waitUs==700 && p.size==10);
        p.read(stream(1,false,1)); check(p.pts==1234 && p.cap==0 && p.waitUs==0 && p.data==first);
        for(int n:new int[]{0,33554433,15}){try{p.read(stream(n,true,0));throw new AssertionError();}catch(IOException expected){checks++;}}
        MainActivity.FrameMeter m=new MainActivity.FrameMeter();
        long a=m.arrive(1500,1000000),b=m.arrive(1500,2000000),c=m.arrive(100,3000000);
        check(a>=0 && a<b && b<c);check(m.outputs==0 && m.renders==0);
        check(m.output(a,6000000,true));check(!m.output(b,7000000,false));
        check(!m.output(c,8000000,true));check(m.outputs==3 && m.skips==1 && m.renders==0);
        m.render(a,20000000);m.render(a,24000000);m.render(99999,25000000);
        check(m.renders==1 && m.ageMs==19);m.render(c,40000000);check(m.renders==2 && m.maxGapMs==20);
        MainActivity.FrameWindow v=m.snapshot();check(v.out==3 && v.shown==2 && v.dropped==1 && v.gap==20);
        check(m.snapshot().out==0 && m.snapshot().shown==0);
        for(int i=0;i<500;i++)m.arrive(i,100000000L+i);
        check(m.pending.size()<=256);check(!m.stalled(110000000));check(!m.stalled(5500000000L));
        m.arrive(999,5500000000L);check(m.stalled(5500000001L));
        MainActivity.FrameMeter alternate=new MainActivity.FrameMeter();
        long z=alternate.arrive(0,11000000000L);alternate.output(z,11003000000L,true);
        alternate.render(z,0);check(alternate.renders==1 && alternate.ageMs==0);
        MainActivity.InputPipe pipe=new MainActivity.InputPipe();
        for(int i=0;i<500;i++)pipe.add("p 1 "+i);
        pipe.add("b 0 d");pipe.add("p 5 5");pipe.add("p 6 6");pipe.add("b 0 u");
        check("p 1 499\nb 0 d\np 6 6\nb 0 u".equals(pipe.batch()));
        pipe.add("p 1 1");pipe.end();pipe.add("p 2 2");check(pipe.batch()==null);
        System.out.println("PASS playback checks="+checks);
    }
}
