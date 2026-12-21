package cn.xjann.remote;
import java.io.*;
public class UpdateTest {
    static int count;
    static void ok(boolean b) {if(!b) throw new AssertionError("failed "+count);count++;}
    public static void main(String[] args)throws Exception {
        ok(Release.newer(100,99));ok(!Release.newer(47,47));ok(!Release.newer(46,47));
        ok(!Release.valid(47,"0.47","../x.apk",234));
        ok(!Release.valid(47,"0.47","yuankong-mobile-0.47.apk",0));
        ok(!Release.valid(47,"0.47","yuankong-mobile-0.47.apk",Integer.MAX_VALUE));
        ok(Release.valid(47,"0.47","yuankong-mobile-0.47.apk",200000));
        if(args.length>0) {
            byte[] data=java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(args[0]));
            byte[] sig=java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(args[1]));
            ok(Release.signed(data,sig)); data[0]^=1;ok(!Release.signed(data,sig));
            byte[] apk=java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(args[2]));
            ok(Release.hash(apk).equals(args[3]));apk[0]^=1;ok(!Release.hash(apk).equals(args[3]));
        }
        System.out.println("update checks="+count);
    }
}
