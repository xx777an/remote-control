package cn.xjann.remote;
public final class FileTest {
    static int n;
    static void ok(boolean b){if(!b)throw new AssertionError(n);n++;}
    public static void main(String[] args)throws Exception {
        for(String s:new String[]{"", ".", "..", "a/b", "a\\b", "a:ads", "NUL.txt", "bad.", "x ", "~rtc-abc"})ok(!MobileFiles.Names.valid(s));
        ok(MobileFiles.Names.valid("测试 123.jpg"));
        ok(MobileFiles.Names.parent("a/b").equals("a"));ok(MobileFiles.Names.parent("a").isEmpty());
        ok(MobileFiles.Names.join("","x").equals("x"));ok(MobileFiles.Names.join("a","x").equals("a/x"));
        ok(MobileFiles.Names.inside("D/x","D/x/y"));ok(!MobileFiles.Names.inside("D/x","D/xx"));
        ok(MobileFiles.Names.percent(0,0)==0);ok(MobileFiles.Names.percent(5L<<30,10L<<30)==50);
        MobileFiles.Gate g=new MobileFiles.Gate();g.pause();final boolean[] passed={false};
        Thread t=new Thread(()->{try{g.check();passed[0]=true;}catch(Exception ex){}});t.start();Thread.sleep(60);ok(!passed[0]);g.resume();t.join(500);ok(passed[0]);g.pause();g.stop();
        try{g.check();throw new AssertionError();}catch(java.io.InterruptedIOException e){n++;}
        System.out.println("PASS file checks="+n);
    }
}
