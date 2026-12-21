package cn.xjann.remote;
public final class RecoveryTest {
    static int checks;
    static void check(boolean b){if(!b)throw new AssertionError("check " + checks);checks++;}
    public static void main(String[] args) throws Exception {
        MainActivity.Recovery r=new MainActivity.Recovery();
        check(!r.pending());
        int a=r.begin(1000);
        check(r.pending() && r.current(a));
        check(r.begin(1001)==a && r.delay()==0);
        int b=r.retry();
        check(b!=a && !r.current(a) && r.delay()==500);
        check(!r.ready(a,1500));
        for(int i=0;i<9;i++)r.retry();
        check(r.delay()==5000 && !r.expired(60999) && r.expired(61000));
        int fresh=r.reroute();
        check(r.delay()==0 && !r.ready(fresh,61001));
        r.cancel();check(!r.pending() && !r.current(fresh));
        int c=r.begin(80000);
        check(!r.ready(fresh,80001) && r.ready(c,80002) && !r.pending());
        int d=r.begin(81000);r.cancel();check(!r.ready(d,81010));
        MainActivity.InputPipe pipe = new MainActivity.InputPipe();
        pipe.add("first"); pipe.add("second");
        check("first\nsecond".equals(pipe.batch()));
        pipe.add("must-not-replay"); pipe.end();
        check(pipe.batch()==null);
        MainActivity.InputPipe newer = new MainActivity.InputPipe();
        newer.add("new"); check("new".equals(newer.batch()));
        MainActivity.NetChange n = new MainActivity.NetChange();
        check(!n.update("wifi")); check(!n.update("wifi"));
        check(n.update("mobile")); check(!n.lost("wifi"));
        check(n.lost("mobile")); check(n.update("wifi"));
        System.out.println("PASS recovery checks="+checks);
    }
}
