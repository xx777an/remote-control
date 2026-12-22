package cn.xjann.remote;
import static cn.xjann.remote.MainActivity.*;
public final class RouteTest {
    static int checks;
    static void check(boolean b){if(!b)throw new AssertionError("check "+checks);checks++;}
    static VideoPacket packet(long pts,int first){VideoPacket p=new VideoPacket();p.pts=pts;p.size=1;p.data[0]=(byte)first;return p;}
    static java.io.InputStream stream(int... seq){
        java.nio.ByteBuffer buf=java.nio.ByteBuffer.allocate(13*seq.length).order(java.nio.ByteOrder.LITTLE_ENDIAN);
        for(int p:seq)buf.putInt(1).putLong(p).put((byte)7);
        return new java.io.ByteArrayInputStream(buf.array());
    }
    public static void main(String[] args)throws Exception{
        String target="000000000|192.0.2.1|";
        check("TCP".equals(VideoRoute.label("LAN",false)));
        check("中继".equals(VideoRoute.label("Relay",false)));
        check("IPv6".equals(VideoRoute.label("IPv6",false)));
        check("UDP".equals(VideoRoute.label("Relay",true)));
        check(VideoRoute.order("").equals("LAN LAN IPv6 Relay"));
        check(VideoRoute.order("LAN").equals("LAN LAN IPv6 Relay"));
        check(VideoRoute.order("IPv6").equals("IPv6 LAN LAN Relay"));
        check(VideoRoute.order("Relay").equals("Relay"));
        check(VideoRoute.probeDelay(0)==5000 && VideoRoute.probeDelay(1)==10000);
        check(VideoRoute.probeDelay(9)==30000);
        FrameJoin j=new FrameJoin(); VideoPacket p=packet(20,7);
        check(!j.offer(p));check(!j.accept(packet(19,7)));check(j.waiting());
        check(!j.accept(packet(20,8)));check(!j.waiting() && !j.joined);
        check(!j.offer(packet(21,9)));check(j.accept(packet(21,9)));check(j.joined);
        FrameJoin k=new FrameJoin();check(!k.accept(packet(41,3)));check(!k.offer(packet(40,2)) && !k.waiting());
        check(k.offer(packet(41,3)) && k.joined);
        FrameJoin z=new FrameJoin();z.offer(packet(30,1));z.cancel();
        check(!z.waiting() && !z.accept(packet(30,1)) && !z.joined);
        FrameJoin bad=new FrameJoin();bad.offer(packet(0,2));check(!bad.accept(packet(0,2)) && !bad.joined);
        VideoRoute old=new VideoRoute(null,"Relay"),fresh=new VideoRoute(null,"LAN");
        VideoSource s=new VideoSource(old,target,"",stream(3,4,5,6));
        Candidate failed=new Candidate(fresh,stream());s.pending=failed;
        failed.join.offer(packet(3,7));VideoPacket got=new VideoPacket();
        s.read(got);check(got.pts==3 && failed.join.joined && s.needsDirect());
        s.read(got);check(got.pts==4 && s.needsDirect() && s.pending==null);
        Candidate good=new Candidate(fresh,stream(6,7));s.pending=good;
        good.join.offer(packet(5,7));s.read(got);check(got.pts==5 && s.active==null);
        s.read(got);check(got.pts==6 && !s.needsDirect() && "TCP".equals(s.label()));
        s.read(got);check(got.pts==7);s.close();check(s.stopped);
        System.out.println("PASS route checks="+checks);
    }
}
