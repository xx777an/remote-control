package cn.xjann.remote;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Handler;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.*;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocket;

/** UU-style phone <-> PC file manager. Remote disk access runs as the active desktop user, never as the Windows service. */
public final class MobileFiles {
    static final int PICK_LOCAL=5101, PICK_UPLOADS=5102, PICK_FOLDER=5103, PICK_DOWN=5104;
    static final int BLOCK=512*1024;

    static final class Names {
        static boolean valid(String s) {
            if(s==null||s.isEmpty()||s.length()>255||s.startsWith(".")||s.toLowerCase(Locale.ROOT).startsWith("~rtc-")) return false;
            if(s.endsWith(".")||s.endsWith(" ")||s.contains("/")||s.contains("\\")||s.indexOf(':')>=0) return false;
            for(int i=0;i<s.length();i++) if(s.charAt(i)<32||s.charAt(i)=='*'||s.charAt(i)=='?'||s.charAt(i)=='"'||s.charAt(i)=='<'||s.charAt(i)=='>'||s.charAt(i)=='|') return false;
            String base=s; int dot=s.indexOf('.'); if(dot>=0) base=s.substring(0,dot);
            base=base.replaceAll("[ .]+$","").toUpperCase(Locale.ROOT);
            return !base.matches("CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]");
        }
        static String parent(String p){int i=p.lastIndexOf('/');return i<0?"":p.substring(0,i);}
        static String base(String p){int i=p.lastIndexOf('/');return i<0?p:p.substring(i+1);}
        static String join(String p,String n){return p==null||p.isEmpty()?n:p+"/"+n;}
        static boolean inside(String root,String p){return p.equals(root)||p.startsWith(root+"/");}
        static int percent(long done,long total){if(total<=0)return done>0?100:0;return(int)Math.max(0,Math.min(100,done*100/total));}
        static String bytes(long n){
            if(n<1024)return n+" B"; if(n<1024*1024)return String.format(Locale.ROOT,"%.1f KB",n/1024.0);
            if(n<1024L*1024*1024)return String.format(Locale.ROOT,"%.1f MB",n/1048576.0);
            return String.format(Locale.ROOT,"%.2f GB",n/1073741824.0);
        }
    }
    static final class Gate {
        volatile boolean pause, stopped;
        synchronized void check() throws IOException {
            while(pause&&!stopped) try{wait(200);}catch(InterruptedException e){throw new InterruptedIOException("interrupted");}
            if(stopped)throw new InterruptedIOException("stopped");
        }
        synchronized void resume(){pause=false;notifyAll();}
        synchronized void pause(){pause=true;}
        synchronized void stop(){stopped=true;pause=false;notifyAll();}
    }
    static String hex(byte[] b){StringBuilder s=new StringBuilder();for(byte x:b)s.append(String.format(Locale.ROOT,"%02x",x&255));return s.toString();}
    static String randomId(){byte[] b=new byte[16];new SecureRandom().nextBytes(b);return hex(b);}

    static final class RemoteError extends Exception { RemoteError(String e){super(e);} }
    static final class Link {
        final SSLSocket socket; final InputStream in; final OutputStream out;
        Link(SSLSocket s) throws IOException { socket=s; s.setSoTimeout(30000); in=new BufferedInputStream(s.getInputStream(),65536); out=new BufferedOutputStream(s.getOutputStream(),65536); }
        static void exact(InputStream in,byte[] b,int len) throws IOException { int n=0; while(n<len){int k=in.read(b,n,len-n);if(k<0)throw new EOFException("连接已断开");if(k>0)n+=k;} }
        static void i32(OutputStream o,int v) throws IOException { o.write(v>>>24);o.write(v>>>16);o.write(v>>>8);o.write(v); }
        static int i32(byte[] b,int p){return((b[p]&255)<<24)|((b[p+1]&255)<<16)|((b[p+2]&255)<<8)|(b[p+3]&255);}
        synchronized JSONObject call(JSONObject q,byte[] body,int len) throws Exception {
            byte[] meta=q.toString().getBytes(StandardCharsets.UTF_8);
            if(meta.length>32768||len>BLOCK)throw new IOException("请求无效");
            i32(out,meta.length);i32(out,len);out.write(meta);if(len>0)out.write(body,0,len);out.flush();
            byte[] h=new byte[8];exact(in,h,8);int n=i32(h,0),m=i32(h,4);
            if(n<1||n>32768||m<0||m>BLOCK)throw new IOException("响应无效");
            byte[] j=new byte[n];exact(in,j,n);JSONObject r=new JSONObject(new String(j,StandardCharsets.UTF_8));
            if(!r.optBoolean("ok"))throw new RemoteError(r.optString("error","unknown"));
            if(m>0){if(body==null||body.length<m)throw new IOException("缓冲不足");exact(in,body,m);}
            r.put("_n",m);return r;
        }
        void close(){try{socket.close();}catch(Exception ignored){}}
    }
    static final class Entry { String name,stamp="",docId=""; boolean dir; long size; }
    static List<Entry> parseItems(JSONObject r) throws Exception {
        List<Entry> out=new ArrayList<>();
        if(r.has("items")){JSONArray a=r.getJSONArray("items");for(int i=0;i<a.length();i++){JSONObject o=a.getJSONObject(i);Entry e=new Entry();e.name=o.getString("name");e.dir=o.optBoolean("dir");e.size=o.optLong("size");e.stamp=o.optString("stamp","");out.add(e);}}
        return out;
    }
    static String reason(Throwable e){
        if(e instanceof RemoteError){
            String m=e.getMessage();
            if("exists".equals(m))return"目标名称已存在";if("denied".equals(m))return"没有权限访问此位置";
            if("missing".equals(m))return"文件或文件夹已不存在";if("changed".equals(m))return"文件已发生变化，请重试";
            if("nonempty".equals(m))return"文件夹不为空，无法删除";if("limit".equals(m))return"目录项目过多";
            if("console".equals(m))return"电脑当前没有已登录的桌面用户";if("busy".equals(m))return"文件会话繁忙，请稍后再试";
            if("rejected".equals(m))return"电脑拒绝或等待超时";if("no_such_device".equals(m))return"设备码不存在";
            if("code_or_password".equals(m))return"设备码或密码错误";if("too_many".equals(m))return"尝试次数过多，请稍后再试";
            if("unauthorized".equals(m))return"文件会话已过期，请重新连接";
            return"操作失败";
        }
        if(e instanceof SSLHandshakeException||e instanceof SSLPeerUnverifiedException)return"无法验证电脑身份";
        if(e instanceof SocketTimeoutException)return"网络超时";if(e instanceof EOFException)return"连接已断开";
        if(e instanceof InterruptedIOException)return"已停止";if(e instanceof SSLException)return"加密连接已断开";
        if(e instanceof java.net.UnknownHostException)return"无法解析设备地址";
        String m=e==null?"":e.getMessage();return m==null||m.isEmpty()?e.getClass().getSimpleName():m;
    }

    static final class Task {
        String id=randomId(),dir="up"; String name="",sourcePath="",remoteParent="";
        volatile long size,done,bytes,lastTick,started;
        volatile String state="queued",error="";
        volatile boolean active=false;
        boolean folder;
        Uri sourceUri, destTree; String localUri="",localDocId="",remoteStamp="",destDocId="";
        transient Gate gate=new Gate();
        String label(){return dir.equals("down")?"下载":dir.equals("mkdir")?"新建文件夹":"上传";}
        JSONObject json()throws Exception{
            JSONObject o=new JSONObject();o.put("id",id);o.put("dir",dir);o.put("folder",folder);o.put("name",name);
            o.put("size",size);o.put("done",done);o.put("sourcePath",sourcePath);o.put("remoteParent",remoteParent);
            o.put("sourceUri",sourceUri==null?"":sourceUri.toString());o.put("destTree",destTree==null?"":destTree.toString());
            o.put("localUri",localUri);o.put("localDocId",localDocId);o.put("remoteStamp",remoteStamp);o.put("destDocId",destDocId);
            o.put("state",state.equals("running")?"paused":state);o.put("error",error);return o;
        }
        static Task from(JSONObject o){
            Task t=new Task();t.id=o.optString("id",randomId());t.dir=o.optString("dir","up");t.folder=o.optBoolean("folder");t.name=o.optString("name");
            t.size=o.optLong("size");t.done=o.optLong("done");t.sourcePath=o.optString("sourcePath");t.remoteParent=o.optString("remoteParent");
            String s=o.optString("sourceUri");if(!s.isEmpty())t.sourceUri=Uri.parse(s);s=o.optString("destTree");if(!s.isEmpty())t.destTree=Uri.parse(s);
            t.localUri=o.optString("localUri");t.localDocId=o.optString("localDocId");t.remoteStamp=o.optString("remoteStamp");t.destDocId=o.optString("destDocId");
            t.state=o.optString("state","paused");t.error=o.optString("error");return t;
        }
    }

    static final class LocalStorage {
        final android.content.ContentResolver cr;
        LocalStorage(android.content.ContentResolver cr){this.cr=cr;}
        String rootId(Uri tree){return DocumentsContract.getTreeDocumentId(tree);}
        Uri docUri(Uri tree,String id){return DocumentsContract.buildDocumentUriUsingTree(tree,id);}
        List<Entry> children(Uri tree,String parentId)throws Exception{
            String pid=parentId==null||parentId.isEmpty()?rootId(tree):parentId;
            Uri children=DocumentsContract.buildChildDocumentsUriUsingTree(tree,pid);
            Cursor c=cr.query(children,new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID,DocumentsContract.Document.COLUMN_DISPLAY_NAME,DocumentsContract.Document.COLUMN_MIME_TYPE,DocumentsContract.Document.COLUMN_SIZE},null,null,null);
            if(c==null)throw new IOException("无法读取手机文件夹");
            List<Entry> out=new ArrayList<>();
            try{while(c.moveToNext()){String id=c.getString(0),name=c.getString(1),mime=c.getString(2);if(name==null||name.startsWith("."))continue;Entry e=new Entry();e.name=name;e.dir=DocumentsContract.Document.MIME_TYPE_DIR.equals(mime);e.size=c.isNull(3)?0:c.getLong(3);e.docId=id;e.stamp=id;out.add(e);}}finally{c.close();}
            Collections.sort(out,new Comparator<Entry>(){public int compare(Entry a,Entry b){if(a.dir!=b.dir)return a.dir?-1:1;return a.name.compareToIgnoreCase(b.name);}});
            return out;
        }
        String name(Uri uri){Cursor c=null;try{c=cr.query(uri,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null);if(c!=null&&c.moveToFirst())return c.getString(0);}catch(Exception ignored){}finally{if(c!=null)c.close();}return "未命名";}
        long size(Uri uri){Cursor c=null;try{c=cr.query(uri,new String[]{OpenableColumns.SIZE},null,null,null);if(c!=null&&c.moveToFirst()&&!c.isNull(0))return c.getLong(0);}catch(Exception ignored){}finally{if(c!=null)c.close();}return -1;}
        long docSize(Uri tree,String docId){return size(docUri(tree,docId));}
        Uri createDir(Uri tree,String parentId,String name)throws Exception{Uri u=DocumentsContract.createDocument(cr,docUri(tree,parentId),DocumentsContract.Document.MIME_TYPE_DIR,name);if(u==null)throw new IOException("无法创建文件夹");return u;}
        Uri createFile(Uri tree,String parentId,String name)throws Exception{Uri u=DocumentsContract.createDocument(cr,docUri(tree,parentId),"application/octet-stream",name);if(u==null)throw new IOException("无法创建文件");return u;}
        boolean delete(Uri tree,String docId)throws Exception{return DocumentsContract.deleteDocument(cr,docUri(tree,docId));}
        String rename(Uri tree,String docId,String name)throws Exception{Uri u=DocumentsContract.renameDocument(cr,docUri(tree,docId),name);if(u==null)throw new IOException("无法重命名");return DocumentsContract.getDocumentId(u);}
        boolean isDir(Uri tree,String docId)throws Exception{Cursor c=null;try{c=cr.query(docUri(tree,docId),new String[]{DocumentsContract.Document.COLUMN_MIME_TYPE},null,null,null);return c!=null&&c.moveToFirst()&&DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(0));}finally{if(c!=null)c.close();}}
        void copyContent(Uri tree,String src,String destName,String destParent,boolean move)throws Exception{
            if(isDir(tree,src)){Uri d=createDir(tree,destParent,destName);String did=DocumentsContract.getDocumentId(d);List<Entry> kids=children(tree,src);for(Entry e:kids)copyContent(tree,e.docId,e.name,did,move);if(move)delete(tree,src);}
            else{Uri d=createFile(tree,destParent,destName);InputStream in=read(docUri(tree,src));OutputStream out=write(d,"w");try{byte[] b=new byte[BLOCK];int n;while((n=in.read(b))>=0)if(n>0)out.write(b,0,n);}finally{try{in.close();}catch(Exception ignored){}try{out.close();}catch(Exception ignored){}}if(move)delete(tree,src);}
        }
        InputStream read(Uri uri)throws Exception{InputStream in=cr.openInputStream(uri);if(in==null)throw new IOException("无法读取手机文件");return in;}
        OutputStream write(Uri uri,String mode)throws Exception{OutputStream o=cr.openOutputStream(uri,mode);if(o==null)throw new IOException("无法写入手机文件");return o;}
    }


    static String systemDocIcon(String name, boolean dir) {
        if (dir) return "ic_doc_folder";
        int dot = name == null ? -1 : name.lastIndexOf('.');
        String ext = dot < 0 ? "" : name.substring(dot + 1).toLowerCase(Locale.ROOT);
        if (ext.equals("pdf")) return "ic_doc_pdf";
        if (ext.equals("doc") || ext.equals("docx") || ext.equals("rtf") || ext.equals("odt")) return "ic_doc_word";
        if (ext.equals("xls") || ext.equals("xlsx") || ext.equals("csv") || ext.equals("ods")) return "ic_doc_excel";
        if (ext.equals("ppt") || ext.equals("pptx") || ext.equals("odp")) return "ic_doc_powerpoint";
        if (ext.matches("jpg|jpeg|png|gif|bmp|webp|heic|heif|svg|ico|tif|tiff|raw|dng")) return "ic_doc_image";
        if (ext.matches("mp4|mkv|avi|mov|wmv|webm|flv|m4v|3gp|ts|rmvb|mpg|mpeg")) return "ic_doc_video";
        if (ext.matches("mp3|wav|flac|aac|ogg|m4a|wma|ape|opus|amr|mid|midi")) return "ic_doc_audio";
        if (ext.matches("zip|rar|7z|tar|gz|bz2|xz|iso|cab|zst")) return "ic_doc_compressed";
        if (ext.equals("apk") || ext.equals("apks") || ext.equals("xapk")) return "ic_doc_apk";
        if (ext.matches("js|mjs|ts|java|kt|py|c|cpp|cc|h|hpp|cs|go|rs|json|xml|html|htm|css|scss|sh|bat|cmd|ps1|yml|yaml|sql|php|rb|swift|vue")) return "ic_doc_codes";
        if (ext.matches("ttf|otf|woff|woff2|eot")) return "ic_doc_font";
        if (ext.matches("pem|crt|cer|der|pfx|p12|jks|key")) return "ic_doc_certificate";
        if (ext.matches("txt|md|log|ini|conf|cfg|nfo|srt|ass")) return "ic_doc_text";
        return "ic_doc_generic";
    }

    static android.graphics.drawable.Drawable systemFileIcon(String name, boolean dir, int fallbackColor) {
        String res = systemDocIcon(name, dir);
        try {
            int id = android.content.res.Resources.getSystem().getIdentifier(res, "drawable", "android");
            if (id == 0) id = android.content.res.Resources.getSystem().getIdentifier("ic_doc_generic", "drawable", "android");
            if (id != 0) {
                android.graphics.drawable.Drawable d = android.content.res.Resources.getSystem().getDrawable(id);
                if (d != null) return d;
            }
        } catch (Exception ignored) {}
        return new FileGlyph(dir, fallbackColor);
    }

    static final class FileGlyph extends android.graphics.drawable.Drawable {
        final boolean folder; final int color; final Paint paint=new Paint(3);
        FileGlyph(boolean dir,int color){folder=dir;this.color=color;paint.setColor(color);paint.setStyle(Paint.Style.STROKE);paint.setStrokeCap(Paint.Cap.ROUND);paint.setStrokeJoin(Paint.Join.ROUND);paint.setAntiAlias(true);}
        @Override public void draw(Canvas c){
            android.graphics.Rect rr=getBounds();float w=rr.width(),h=rr.height(),l=rr.left+w*0.14f,t=rr.top+h*0.10f,r=rr.right-w*0.14f,b=rr.bottom-h*0.10f;
            if(folder){Path p=new Path();p.moveTo(l,b);p.lineTo(l,t+h*0.14f);p.lineTo(rr.left+w*0.42f,t+h*0.14f);p.lineTo(rr.left+w*0.53f,t+h*0.27f);p.lineTo(r,t+h*0.27f);p.lineTo(r,b);p.close();c.drawPath(p,paint);}
            else{Path p=new Path();p.moveTo(l+w*0.08f,t);p.lineTo(r-w*0.20f,t);p.lineTo(r,t+h*0.22f);p.lineTo(r,b);p.lineTo(l+w*0.08f,b);p.close();c.drawPath(p,paint);c.drawLine(l+w*0.23f,t+h*0.46f,r-w*0.16f,t+h*0.46f,paint);c.drawLine(l+w*0.23f,t+h*0.64f,r-w*0.16f,t+h*0.64f,paint);}
        }
        @Override public int getIntrinsicWidth(){return 72;} @Override public int getIntrinsicHeight(){return 72;}
        @Override public void setAlpha(int a){paint.setAlpha(a);} @Override public void setColorFilter(android.graphics.ColorFilter cf){paint.setColorFilter(cf);}
        @Override public int getOpacity(){return android.graphics.PixelFormat.TRANSLUCENT;}
    }

    public static final class Screen {
        final MainActivity act; final JSONObject item; final Handler ui; final SharedPreferences prefs; final LocalStorage local;
        final FrameLayout overlay; final LinearLayout root, actions, list, queuePanel, queueBox;
        final ScrollView queueScroll; final TextView pathView,statusView,titleView,tabPc,tabPhone;
        final List<Entry> entries=new ArrayList<>(); final LinkedHashSet<String> selected=new LinkedHashSet<>();
        final List<Task> tasks=new ArrayList<>(); final List<FrameLayout> masks=new ArrayList<>();
        final Object queueLock=new Object();
        volatile boolean closed=false, running=false, connecting=false, requestMode=false;
        volatile Link link; volatile String remotePath="",mode="remote";
        String code="",password="",localTreeName="";
        Uri localTree; final ArrayList<String> localIds=new ArrayList<>(),localNames=new ArrayList<>();
        volatile int pickPurpose=0;
        int C_BG,C_CARD,C_TEXT,C_MUTED,C_ACCENT,C_BORDER,C_DIVIDER,C_ERROR,C_INPUT_BG,C_SUB,C_OVERLAY,C_INPUT_HINT;

        public Screen(MainActivity a,JSONObject it){
            act=a; item=it; ui=a.ui; prefs=a.prefs;
            C_BG=a.C_BG;C_CARD=a.C_CARD;C_TEXT=a.C_TEXT;C_MUTED=a.C_MUTED;C_ACCENT=a.C_ACCENT;C_BORDER=a.C_BORDER;C_DIVIDER=a.C_DIVIDER;C_ERROR=a.C_ERROR;C_INPUT_BG=a.C_INPUT_BG;C_SUB=a.C_SUB;C_OVERLAY=a.C_OVERLAY;C_INPUT_HINT=a.C_INPUT_HINT;
            local=new LocalStorage(a.getContentResolver()); code=it.optString("code","");
            overlay=new FrameLayout(a);overlay.setBackgroundColor(C_BG);overlay.setClickable(true);
            root=new LinearLayout(a);root.setOrientation(LinearLayout.VERTICAL);root.setFitsSystemWindows(true);root.setBackgroundColor(C_BG);overlay.addView(root,new FrameLayout.LayoutParams(-1,-1));
            LinearLayout header=new LinearLayout(a);header.setOrientation(LinearLayout.HORIZONTAL);header.setGravity(Gravity.CENTER_VERTICAL);header.setPadding(dp(4),dp(8),dp(8),dp(4));
            TextView back=new TextView(a);back.setText("‹");back.setTextSize(28);back.setTextColor(C_TEXT);back.setGravity(Gravity.CENTER);back.setPadding(dp(12),0,dp(12),0);back.setOnClickListener(v->back());header.addView(back);
            titleView=new TextView(a);titleView.setText(it.optString("name",it.optString("code","电脑"))+" · 文件管理");titleView.setTextSize(16);titleView.setTypeface(Typeface.DEFAULT_BOLD);titleView.setTextColor(C_TEXT);titleView.setSingleLine(true);titleView.setEllipsize(TextUtils.TruncateAt.MIDDLE);header.addView(titleView,new LinearLayout.LayoutParams(0,-2,1));
            TextView refresh=new TextView(a);refresh.setText("刷新");refresh.setTextColor(C_ACCENT);refresh.setTextSize(13);refresh.setPadding(dp(10),dp(8),dp(8),dp(8));refresh.setOnClickListener(v->refresh());header.addView(refresh);
            TextView close=new TextView(a);close.setText("关闭");close.setTextColor(C_MUTED);close.setTextSize(13);close.setPadding(dp(8),dp(8),dp(8),dp(8));close.setOnClickListener(v->closeAll());header.addView(close);
            root.addView(header);
            pathView=new TextView(a);pathView.setTextColor(C_MUTED);pathView.setTextSize(12);pathView.setSingleLine(true);pathView.setEllipsize(TextUtils.TruncateAt.MIDDLE);pathView.setPadding(dp(14),dp(4),dp(14),dp(8));root.addView(pathView);
            LinearLayout tabs=new LinearLayout(a);tabs.setOrientation(LinearLayout.HORIZONTAL);tabs.setPadding(dp(10),0,dp(10),dp(4));
            tabPc=tab("电脑");tabPhone=tab("手机");tabs.addView(tabPc);tabs.addView(tabPhone);root.addView(tabs);
            HorizontalScrollView actScroll=new HorizontalScrollView(a);actScroll.setHorizontalScrollBarEnabled(false);actions=new LinearLayout(a);actions.setOrientation(LinearLayout.HORIZONTAL);actions.setPadding(dp(8),0,dp(8),dp(6));actScroll.addView(actions);root.addView(actScroll);
            statusView=new TextView(a);statusView.setText("正在连接电脑…");statusView.setTextColor(C_MUTED);statusView.setTextSize(11);statusView.setPadding(dp(14),dp(2),dp(14),dp(6));statusView.setOnClickListener(v->{if(!running&&!connecting){if(!requestMode&&!password.matches("[0-9]{6}"))connectPrompt();else connect();}});root.addView(statusView);
            ScrollView listScroll=new ScrollView(a);listScroll.setFillViewport(true);root.addView(listScroll,new LinearLayout.LayoutParams(-1,0,1));
            list=new LinearLayout(a);list.setOrientation(LinearLayout.VERTICAL);listScroll.addView(list,new ScrollView.LayoutParams(-1,-2));
            queuePanel=new LinearLayout(a);queuePanel.setOrientation(LinearLayout.VERTICAL);bg(queuePanel,C_INPUT_BG,0);queuePanel.setPadding(0,dp(4),0,0);queuePanel.setVisibility(View.GONE);root.addView(queuePanel);
            queueScroll=new ScrollView(a);queuePanel.addView(queueScroll,new LinearLayout.LayoutParams(-1,dp(140)));
            queueBox=new LinearLayout(a);queueBox.setOrientation(LinearLayout.VERTICAL);queueScroll.addView(queueBox,new ScrollView.LayoutParams(-1,-2));
            tabPc.setOnClickListener(v->switchMode("remote"));tabPhone.setOnClickListener(v->switchMode("local"));
            String lt=prefs.getString("fm_local_tree","");if(!lt.isEmpty())try{localTree=Uri.parse(lt);localTreeName=local.name(local.docUri(localTree,local.rootId(localTree)));if(localTreeName.equals("未命名"))localTreeName="手机存储";}catch(Exception ignored){localTree=null;}
            String pwd=act.decryptLocal(it.optString("pwd_enc",""));password=pwd;
            requestMode=it.optBoolean("request",false)&&!pwd.matches("[0-9]{6}");
            loadTasks();act.root.addView(overlay,new FrameLayout.LayoutParams(-1,-1));
            switchMode("remote");
            Thread qt=new Thread(this::queueLoop,"fm-queue");qt.setDaemon(true);qt.start();
            if(requestMode||pwd.matches("[0-9]{6}"))connect();else connectPrompt();
        }
        int dp(int v){return act.dp(v);}
        void bg(View v,int color,int radius){if(radius>0)v.setBackground(act.bg(color,radius));else v.setBackgroundColor(color);}
        TextView tab(String s){TextView t=new TextView(act);t.setText(s);t.setTextSize(14);t.setGravity(Gravity.CENTER);t.setPadding(0,dp(10),0,dp(10));t.setLayoutParams(new LinearLayout.LayoutParams(0,dp(40),1));return t;}
        TextView actBtn(String s,int bg,int fg){TextView t=new TextView(act);t.setText(s);t.setTextColor(fg);t.setTextSize(12);t.setGravity(Gravity.CENTER);t.setSingleLine(true);t.setPadding(dp(12),0,dp(12),0);t.setBackground(act.bg(bg,9));LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-2,dp(34));p.rightMargin=dp(6);t.setLayoutParams(p);t.setClickable(true);return t;}
        void updateTabs(){boolean pc=mode.equals("remote");tabPc.setTextColor(pc?C_ACCENT:C_MUTED);tabPc.setTypeface(pc?Typeface.DEFAULT_BOLD:Typeface.DEFAULT);tabPc.setBackground(pc?act.outline(C_CARD,12,C_BORDER):null);tabPhone.setTextColor(!pc?C_ACCENT:C_MUTED);tabPhone.setTypeface(!pc?Typeface.DEFAULT_BOLD:Typeface.DEFAULT);tabPhone.setBackground(!pc?act.outline(C_CARD,12,C_BORDER):null);}
        void updateHeader(){if(closed)return;String host=item.optString("name",code);String p;
            if(mode.equals("remote"))p=remotePath.isEmpty()?"选择磁盘":remotePath;
            else if(localTree==null)p="手机存储（未选择）";
            else{StringBuilder sb=new StringBuilder(localNames.isEmpty()?localTreeName:localNames.get(0));for(int i=1;i<localNames.size();i++)sb.append("/").append(localNames.get(i));p=sb.toString();}
            pathView.setText(host+"  ›  "+p);updateTabs();
        }
        void closeLink(){Link l=link;link=null;if(l!=null)l.close();}
        void switchMode(String m){if(closed)return;mode=m;updateHeader();if(m.equals("remote")){buildActions();if(!running&&!connecting){entries.clear();selected.clear();renderList();}else if(running){selected.clear();listRemote();}}else{buildActions();refreshLocal();}}
        void refresh(){if(mode.equals("remote")){if(running)listRemote();else if(!connecting){if(!requestMode&&!password.matches("[0-9]{6}"))connectPrompt();else connect();}}else{if(localTree!=null)refreshLocal();else buildActions();}}
        void buildActions(){
            actions.removeAllViews();
            if(mode.equals("remote")){
                TextView a=actBtn("传文件",C_ACCENT,Color.WHITE);a.setOnClickListener(v->pickUploadFiles());actions.addView(a);
                TextView b=actBtn("传文件夹",C_INPUT_BG,C_TEXT);b.setOnClickListener(v->pickUploadFolder());actions.addView(b);
                TextView c=actBtn("下载",C_INPUT_BG,C_TEXT);c.setOnClickListener(v->pickDownloadDest());actions.addView(c);
                TextView d=actBtn("全选",C_INPUT_BG,C_TEXT);d.setOnClickListener(v->toggleAll());actions.addView(d);
                TextView e=actBtn("管理",C_INPUT_BG,C_TEXT);e.setOnClickListener(v->remoteManage());actions.addView(e);
            }else{
                if(localTree==null){TextView p=actBtn("选择手机文件夹",C_ACCENT,Color.WHITE);p.setOnClickListener(v->pickLocalTree());actions.addView(p);}
                else{
                    TextView mk=actBtn("新建文件夹",C_ACCENT,Color.WHITE);mk.setOnClickListener(v->promptNewFolder());actions.addView(mk);
                    TextView sl=actBtn("全选",C_INPUT_BG,C_TEXT);sl.setOnClickListener(v->toggleAll());actions.addView(sl);
                    TextView mg=actBtn("管理",C_INPUT_BG,C_TEXT);mg.setOnClickListener(v->localManage());actions.addView(mg);
                    TextView ch=actBtn("更换位置",C_INPUT_BG,C_TEXT);ch.setOnClickListener(v->pickLocalTree());actions.addView(ch);
                }
            }
        }
        FrameLayout dialog(){final FrameLayout mask=new FrameLayout(act);mask.setBackgroundColor(C_OVERLAY);mask.setClickable(true);overlay.addView(mask,new FrameLayout.LayoutParams(-1,-1));LinearLayout card=new LinearLayout(act);card.setOrientation(LinearLayout.VERTICAL);card.setBackground(act.bg(C_CARD,20));card.setPadding(dp(20),dp(18),dp(20),dp(12));card.setClickable(true);mask.addView(card,new FrameLayout.LayoutParams((int)(act.getResources().getDisplayMetrics().widthPixels*0.88f),-2,Gravity.CENTER));masks.add(mask);return mask;}
        LinearLayout card(FrameLayout mask){return (LinearLayout)mask.getChildAt(0);}
        void dismiss(FrameLayout mask){if(mask==null||!masks.contains(mask))return;overlay.removeView(mask);masks.remove(mask);try{InputMethodManager im=(InputMethodManager)act.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);if(im!=null)im.hideSoftInputFromWindow(mask.getWindowToken(),0);}catch(Exception ignored){}}
        void title(LinearLayout card,String s,String sub){card.addView(act.dialogTitle(s,sub));}
        TextView okBtn(String s,int bg,int fg,Runnable r){TextView b=act.dialogButton(s,bg,fg);b.setOnClickListener(v->r.run());return b;}
        void buttons(LinearLayout card,TextView... bs){LinearLayout row=new LinearLayout(act);row.setOrientation(LinearLayout.HORIZONTAL);row.setPadding(0,dp(8),0,0);for(TextView b:bs)row.addView(b,new LinearLayout.LayoutParams(0,dp(38),1));card.addView(row);}
        void menuRow(LinearLayout card,String s,int color,Runnable r){TextView t=new TextView(act);t.setText(s);t.setTextColor(color);t.setTextSize(14);t.setPadding(dp(4),dp(13),dp(4),dp(13));t.setOnClickListener(v->r.run());card.addView(t);}
        void inputDialog(final String title,final String hint,final String initial,final boolean password,final boolean numeric,final java.util.function.Consumer<String> ok){
            final FrameLayout mask=dialog();final LinearLayout card=card(mask);title(card,title,"");final EditText in=act.dialogInput(hint,initial,password,numeric);card.addView(in,new LinearLayout.LayoutParams(-1,-2));final TextView err=new TextView(act);err.setTextColor(C_ERROR);err.setTextSize(11);card.addView(err);
            buttons(card,okBtn("确定",C_ACCENT,Color.WHITE,()->{if(!closed&&masks.contains(mask)){String val=in.getText().toString();dismiss(mask);ok.accept(val);}}),okBtn("取消",C_INPUT_BG,C_TEXT,()->dismiss(mask)));
            in.requestFocus();in.setSelection(0,in.getText().length());ui.postDelayed(()->showIme(in),150);
        }
        void showIme(EditText v){try{InputMethodManager im=(InputMethodManager)act.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);im.showSoftInput(v,InputMethodManager.SHOW_IMPLICIT);}catch(Exception ignored){}}
        void confirmDialog(String title,String text,String action,Runnable yes){final FrameLayout mask=dialog();LinearLayout card=card(mask);title(card,title,text);buttons(card,okBtn(action,C_ERROR,Color.WHITE,()->{dismiss(mask);yes.run();}),okBtn("取消",C_INPUT_BG,C_TEXT,()->dismiss(mask)));}

        void connectPrompt(){
            if(closed||connecting||running)return;
            final FrameLayout mask=dialog();final LinearLayout card=card(mask);
            title(card,"连接文件管理",requestMode?"需要在电脑上确认这次文件管理申请":"输入这台电脑的 6 位连接密码");
            final EditText in=requestMode?null:act.dialogInput("6 位密码","",true,true);if(in!=null)card.addView(in,new LinearLayout.LayoutParams(-1,-2));
            final TextView err=new TextView(act);err.setTextColor(C_ERROR);err.setTextSize(11);card.addView(err);
            buttons(card,okBtn(requestMode?"发起申请":"连接",C_ACCENT,Color.WHITE,()->{if(in!=null){String p=in.getText().toString().trim();if(!p.matches("[0-9]{6}")){err.setText("请输入 6 位密码");return;}password=p;}dismiss(mask);connect();}),okBtn("稍后再试",C_INPUT_BG,C_TEXT,()->dismiss(mask)));
            if(in!=null){in.requestFocus();ui.postDelayed(()->showIme(in),150);}
        }
        void connect(){
            if(closed||connecting)return;
            if(!requestMode&&!password.matches("[0-9]{6}")){connectPrompt();return;}
            connecting=true;running=false;closeLink();statusView.setText(requestMode?"正在向电脑发起申请，等待确认…":"正在连接电脑…");entries.clear();selected.clear();renderList();
            new Thread(()->{
                SSLSocket login=null,data=null;
                try{
                    String host=act.resolveHost(code);login=MainActivity.openTls(host,9460);login.setSoTimeout(35000);
                    String cmd=requestMode?("REQUEST "+code+" files-v1"):("LOGIN "+code+" "+password+" files-v1");
                    MainActivity.writeLine(login.getOutputStream(),cmd);
                    JSONObject lr=new JSONObject(MainActivity.readLine(login.getInputStream()));
                    if(!lr.optBoolean("ok")){String er=lr.optString("error","unknown");if("code_or_password".equals(er)&&!closed){password="";ui.post(()->{connecting=false;statusView.setText("设备码或密码错误 · 点击重试");connectPrompt();});return;}throw new RemoteError(er);}
                    String ft=lr.optString("token","");if(ft.isEmpty())throw new IOException("未获得文件会话");
                    data=MainActivity.openTls(host,9460);MainActivity.writeLine(data.getOutputStream(),"FILES "+ft);
                    JSONObject dr=new JSONObject(MainActivity.readLine(data.getInputStream()));if(!dr.optBoolean("ok"))throw new RemoteError(dr.optString("error","denied"));
                    if(closed){data.close();return;}
                    Link l=new Link(data);data=null;link=l;running=true;connecting=false;
                    ui.post(()->{if(closed)return;statusView.setText("已连接 · 电脑文件");if(mode.equals("remote"))listRemote();});
                    act.closeQuietly(login);login=null;
                }catch(final Exception e){ui.post(()->{if(closed)return;connecting=false;if(e instanceof RemoteError&&"code_or_password".equals(e.getMessage())){password="";statusView.setText("设备码或密码错误 · 点击重试");connectPrompt();}else statusView.setText("连接失败："+reason(e)+" · 点此重试");});}
                finally{if(login!=null)act.closeQuietly(login);if(data!=null)act.closeQuietly(data);}
            },"fm-connect").start();
        }
        void lost(Exception e){if(closed)return;running=false;Link old=link;link=null;if(old!=null)old.close();ui.post(()->{if(closed)return;statusView.setText("已断开："+reason(e)+" · 点击重新连接");if(mode.equals("remote"))renderList();});}
        boolean connected(){return running&&link!=null;}
        void listRemote(){
            final Link l=link;final String path=remotePath;if(l==null||!running){statusView.setText(connecting?"正在连接电脑…":"未连接 · 点击重试");return;}
            new Thread(()->{
                try{
                    JSONObject q=new JSONObject();q.put("op","list");q.put("path",path);List<Entry> es=new ArrayList<>();
                    while(true){q.put("offset",es.size());JSONObject r=l.call(q,null,0);List<Entry> g=parseItems(r);es.addAll(g);if(!r.optBoolean("more"))break;if(es.size()>=10000)break;}
                    ui.post(()->{if(closed||mode.equals("local")||!path.equals(remotePath))return;if(link!=l||!running){statusView.setText("连接已断开 · 点此重试");return;}entries.clear();selected.clear();entries.addAll(es);statusView.setText("已连接 · 电脑文件");renderList();});
                }catch(final Exception e){if(link==l)lost(e);}
            },"fm-list").start();
        }
        List<Entry> remoteList(String path)throws Exception{
            Link l=link;if(l==null||!running)throw new IOException("未连接电脑");
            JSONObject q=new JSONObject();q.put("op","list");q.put("path",path);List<Entry> all=new ArrayList<>();int off=0;
            while(true){q.put("offset",off);JSONObject r=l.call(q,null,0);List<Entry> g=parseItems(r);all.addAll(g);if(!r.optBoolean("more"))break;off+=g.size();if(off>100000)throw new IOException("目录项目过多");}
            return all;
        }
        void remoteOp(final String label,final Runnable after,final Op op){
            final Link l=link;if(l==null||!running){act.toast("未连接电脑");return;}
            new Thread(()->{try{if(label!=null)ui.post(()->{if(!closed)statusView.setText(label);});op.go(l);if(after!=null)ui.post(()->{if(!closed)after.run();});}
                catch(final Exception e){if(link==l&&linkProblem(e)){lost(e);return;}ui.post(()->{if(!closed)act.toast(reason(e));});}
            },"fm-op").start();
        }
        static boolean linkProblem(Throwable e){if(e instanceof EOFException||e instanceof SocketTimeoutException||e instanceof SSLException)return true;String m=String.valueOf(e.getMessage());return e instanceof IOException&&(m.contains("reset")||m.contains("Broken pipe")||m.contains("closed")||m.contains("timeout")||m.contains("timed out"));}
        interface Op{void go(Link l)throws Exception;}
        String currentLocalId(){return localIds.isEmpty()?local.rootId(localTree):localIds.get(localIds.size()-1);}
        void refreshLocal(){if(closed)return;if(localTree==null){entries.clear();selected.clear();renderList();updateHeader();return;}
            new Thread(()->{try{final String pid=currentLocalId();List<Entry> es=local.children(localTree,pid);ui.post(()->{if(closed||!mode.equals("local")||!pid.equals(currentLocalId()))return;entries.clear();selected.clear();entries.addAll(es);statusView.setText("手机文件");renderList();});}catch(final Exception e){ui.post(()->{if(!closed)statusView.setText("读取手机文件失败："+reason(e));});}},"fm-local-list").start();
        }
        void renderList(){
            if(closed)return;list.removeAllViews();updateHeader();if(selected.isEmpty()&&statusView.getText().toString().startsWith("已选择"))statusView.setText(mode.equals("remote")?(running?"已连接 · 电脑文件":"未连接"):"手机文件");
            if(mode.equals("remote")&&!running){TextView e=new TextView(act);e.setText(connecting?"正在连接电脑…":"未连接电脑 · 点击状态栏重试");e.setTextColor(C_MUTED);e.setTextSize(13);e.setGravity(Gravity.CENTER);e.setPadding(0,dp(28),0,0);list.addView(e);return;}
            if(mode.equals("local")&&localTree==null){TextView e=new TextView(act);e.setText("选择手机里的文件夹后，可以浏览文件并传给电脑。\n只访问你选择的文件夹。");e.setTextColor(C_MUTED);e.setTextSize(13);e.setGravity(Gravity.CENTER);e.setPadding(dp(24),dp(30),dp(24),0);list.addView(e);return;}
            if(!selected.isEmpty())statusView.setText("已选择 "+selected.size()+" 项");
            if(entries.isEmpty()){TextView e=new TextView(act);e.setText("此文件夹为空");e.setTextColor(C_MUTED);e.setTextSize(13);e.setGravity(Gravity.CENTER);e.setPadding(0,dp(28),0,0);list.addView(e);return;}
            for(final Entry e:entries){
                LinearLayout row=new LinearLayout(act);row.setOrientation(LinearLayout.HORIZONTAL);row.setGravity(Gravity.CENTER_VERTICAL);row.setPadding(dp(10),dp(10),dp(12),dp(10));
                final CheckBox cb=new CheckBox(act);cb.setChecked(selected.contains(e.name));cb.setPadding(0,0,0,0);cb.setButtonTintList(android.content.res.ColorStateList.valueOf(C_ACCENT));cb.setLayoutParams(new LinearLayout.LayoutParams(dp(34),dp(34)));
                cb.setOnCheckedChangeListener((v,c)->{if(c)selected.add(e.name);else selected.remove(e.name);statusView.setText(selected.isEmpty()?(mode.equals("remote")?"已连接 · 电脑文件":"手机文件"):"已选择 "+selected.size()+" 项");});
                row.addView(cb);
                ImageView icon=new ImageView(act);icon.setImageDrawable(systemFileIcon(e.name,e.dir,e.dir?C_ACCENT:C_MUTED));LinearLayout.LayoutParams ip=new LinearLayout.LayoutParams(dp(30),dp(30));ip.rightMargin=dp(10);row.addView(icon,ip);
                LinearLayout tc=new LinearLayout(act);tc.setOrientation(LinearLayout.VERTICAL);tc.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
                TextView name=new TextView(act);name.setText(e.name+(e.dir?"/":""));name.setTextColor(C_TEXT);name.setTextSize(14);name.setSingleLine(true);name.setEllipsize(TextUtils.TruncateAt.MIDDLE);tc.addView(name);
                TextView meta=new TextView(act);meta.setText(e.dir?"文件夹":Names.bytes(e.size));meta.setTextColor(C_MUTED);meta.setTextSize(10);tc.addView(meta);
                row.addView(tc);
                TextView more=new TextView(act);more.setText("⋮");more.setTextColor(C_MUTED);more.setTextSize(20);more.setPadding(dp(10),0,dp(2),0);more.setOnClickListener(v->{selected.clear();selected.add(e.name);renderList();if(mode.equals("remote"))remoteManage();else localManage();});row.addView(more);
                row.setOnClickListener(v->{if(e.dir)openDir(e);else cb.setChecked(!cb.isChecked());});
                row.setOnLongClickListener(v->{cb.setChecked(!cb.isChecked());return true;});
                list.addView(row,new LinearLayout.LayoutParams(-1,-2));
                View div=new View(act);div.setBackgroundColor(C_DIVIDER);LinearLayout.LayoutParams dl=new LinearLayout.LayoutParams(-1,Math.max(1,dp(1)));dl.leftMargin=dp(12);dl.rightMargin=dp(12);list.addView(div,dl);
            }
        }
        void openDir(Entry e){
            if(mode.equals("remote")){remotePath=Names.join(remotePath,e.name);entries.clear();selected.clear();updateHeader();renderList();listRemote();}
            else{localIds.add(e.docId);localNames.add(e.name);entries.clear();selected.clear();updateHeader();renderList();refreshLocal();}
        }
        void goUp(){
            if(!selected.isEmpty()){selected.clear();renderList();updateHeader();return;}
            if(mode.equals("remote")){if(remotePath.isEmpty())return;remotePath=Names.parent(remotePath);entries.clear();renderList();listRemote();}
            else{if(localIds.size()>1){localIds.remove(localIds.size()-1);localNames.remove(localNames.size()-1);entries.clear();refreshLocal();updateHeader();}else switchMode("remote");}
        }
        void toggleAll(){if(selected.size()==entries.size())selected.clear();else{selected.clear();for(Entry e:entries)selected.add(e.name);}renderList();}
        void remoteManage(){
            if(remotePath.isEmpty()){act.toast("请先进入电脑上的一个文件夹");return;}
            if(selected.isEmpty()){act.toast("先勾选文件或文件夹");return;}
            final FrameLayout mask=dialog();LinearLayout card=card(mask);title(card,"管理所选（"+selected.size()+" 项）","");
            menuRow(card,"重命名",C_TEXT,()->{if(selected.size()!=1){act.toast("重命名只能选择一项");return;}dismiss(mask);renameRemote(new ArrayList<>(selected).get(0));});
            menuRow(card,"移动到…",C_TEXT,()->{dismiss(mask);chooseRemoteFolder("移动到",path->doMoveCopy(true,path));});
            menuRow(card,"复制到…",C_TEXT,()->{dismiss(mask);chooseRemoteFolder("复制到",path->doMoveCopy(false,path));});
            menuRow(card,"新建文件夹",C_TEXT,()->{dismiss(mask);promptNewFolder();});
            menuRow(card,"删除",C_ERROR,()->{dismiss(mask);confirmDialog("删除所选","将从电脑永久删除 "+selected.size()+" 项，无法撤销","删除",()->deleteRemote());});
            menuRow(card,"取消",C_MUTED,()->dismiss(mask));
        }
        void renameRemote(String old){
            inputDialog("重命名","新名称",old,false,false,nn->{
                if(!Names.valid(nn)){act.toast("名称包含不允许的字符");return;}
                if(nn.equals(old))return;
                remoteOp("正在重命名…",()->{selected.clear();listRemote();},l->{JSONObject q=new JSONObject();q.put("op","move");q.put("path",Names.join(remotePath,old));q.put("to",Names.join(remotePath,nn));l.call(q,null,0);});
            });
        }
        void promptNewFolder(){
            if(mode.equals("remote")&&remotePath.isEmpty()){act.toast("请先进入电脑上的一个文件夹");return;}
            inputDialog("新建文件夹","文件夹名称","新建文件夹",false,false,nn->{
                if(!Names.valid(nn)){act.toast("名称包含不允许的字符");return;}
                if(mode.equals("local")){if(localTree==null)return;new Thread(()->{try{local.createDir(localTree,currentLocalId(),nn);refreshLocal();}catch(final Exception e){ui.post(()->act.toast(reason(e)));}},"fm-mkdir-local").start();}
                else remoteOp("正在创建文件夹…",this::listRemote,l->{JSONObject q=new JSONObject();q.put("op","mkdir");q.put("path",Names.join(remotePath,nn));l.call(q,null,0);});
            });
        }
        void deleteRemote(){final List<String> names=new ArrayList<>(selected);remoteOp("正在删除…",()->{selected.clear();listRemote();},l->{for(String n:names){JSONObject q=new JSONObject();q.put("op","delete");q.put("path",Names.join(remotePath,n));q.put("confirm",true);try{l.call(q,null,0);}catch(RemoteError e){if(!"missing".equals(e.getMessage()))throw e;}}});}
        void doMoveCopy(final boolean move,final String dest){
            final List<String> names=new ArrayList<>(selected);final String src=remotePath;
            remoteOp(move?"正在移动…":"正在复制…",()->{selected.clear();if(!src.equals(dest))listRemote();},l->{for(String n:names){if(move&&Names.inside(Names.join(src,n),dest))throw new IOException("不能移动到自身的子文件夹");JSONObject q=new JSONObject();q.put("op",move?"move":"copy");q.put("path",Names.join(src,n));q.put("to",Names.join(dest,n));l.call(q,null,0);}});
        }
        void chooseRemoteFolder(final String title,final java.util.function.Consumer<String> chosen){
            final FrameLayout mask=dialog();final LinearLayout card=card(mask);title(card,title,"选择电脑上的目标文件夹");
            final TextView pv=new TextView(act);pv.setTextColor(C_MUTED);pv.setTextSize(12);pv.setPadding(0,dp(6),0,dp(4));card.addView(pv);
            final LinearLayout box=new LinearLayout(act);box.setOrientation(LinearLayout.VERTICAL);ScrollView sv=new ScrollView(act);sv.addView(box,new ScrollView.LayoutParams(-1,-2));card.addView(sv,new LinearLayout.LayoutParams(-1,dp(290)));
            final String[] cur={remotePath};
            final Runnable[] load=new Runnable[1];
            load[0]=()->{
                final String path=cur[0];pv.setText(path.isEmpty()?"电脑磁盘":"… / "+path);box.removeAllViews();TextView wait=new TextView(act);wait.setText("正在读取…");wait.setTextColor(C_MUTED);wait.setTextSize(12);wait.setPadding(0,dp(8),0,0);box.addView(wait);
                new Thread(()->{try{final List<Entry> es=remoteList(path);ui.post(()->{if(closed||!masks.contains(mask))return;box.removeAllViews();int n=0;for(final Entry e:es){if(!e.dir)continue;n++;TextView row=new TextView(act);row.setText("▸  "+e.name);row.setTextColor(C_TEXT);row.setTextSize(14);row.setPadding(dp(4),dp(10),dp(4),dp(10));row.setOnClickListener(v->{cur[0]=Names.join(path,e.name);load[0].run();});box.addView(row);}if(n==0){TextView em=new TextView(act);em.setText("没有子文件夹");em.setTextColor(C_MUTED);em.setTextSize(12);em.setPadding(0,dp(8),0,0);box.addView(em);}});}catch(final Exception e){ui.post(()->{if(closed||!masks.contains(mask))return;box.removeAllViews();TextView err=new TextView(act);err.setText("读取失败："+reason(e));err.setTextColor(C_ERROR);err.setTextSize(12);box.addView(err);});}},"fm-fold-pick").start();
            };
            LinearLayout nav=new LinearLayout(act);nav.setOrientation(LinearLayout.HORIZONTAL);
            TextView up=actBtn("上一级",C_INPUT_BG,C_TEXT);up.setOnClickListener(v->{String p=Names.parent(cur[0]);if(!p.equals(cur[0])){cur[0]=p;load[0].run();}});nav.addView(up);
            TextView roots=actBtn("磁盘列表",C_INPUT_BG,C_TEXT);roots.setOnClickListener(v->{cur[0]="";load[0].run();});nav.addView(roots);card.addView(nav);
            buttons(card,okBtn("选择此文件夹",C_ACCENT,Color.WHITE,()->{String target=cur[0];if(target.isEmpty()){act.toast("请先进入一个文件夹");return;}dismiss(mask);chosen.accept(target);}),okBtn("取消",C_INPUT_BG,C_TEXT,()->dismiss(mask)));
            load[0].run();
        }
        void localManage(){
            if(selected.isEmpty()){act.toast("先勾选文件或文件夹");return;}
            FrameLayout mask=dialog();LinearLayout card=card(mask);title(card,"管理所选（"+selected.size()+" 项）","");
            menuRow(card,"重命名",C_TEXT,()->{if(selected.size()!=1){act.toast("重命名只能选择一项");return;}final String old=new ArrayList<>(selected).get(0);dismiss(mask);inputDialog("重命名","新名称",old,false,false,nn->{if(!Names.valid(nn)){act.toast("名称包含不允许的字符");return;}new Thread(()->{try{local.rename(localTree,docIdFor(old),nn);refreshLocal();}catch(final Exception e){ui.post(()->act.toast(reason(e)));}},"fm-rename-local").start();});});
            menuRow(card,"删除",C_ERROR,()->{dismiss(mask);confirmDialog("删除所选","将从手机删除 "+selected.size()+" 项，无法撤销","删除",()->{final List<String> names=new ArrayList<>(selected);new Thread(()->{try{for(String n:names)local.delete(localTree,docIdFor(n));ui.post(()->{selected.clear();refreshLocal();});}catch(final Exception e){ui.post(()->{act.toast("删除失败："+reason(e));refreshLocal();});}},"fm-del-local").start();});});
            menuRow(card,"移动到…",C_TEXT,()->{dismiss(mask);chooseLocalFolder("移动到",dest->localCopyMove(true,dest));});
            menuRow(card,"复制到…",C_TEXT,()->{dismiss(mask);chooseLocalFolder("复制到",dest->localCopyMove(false,dest));});
            menuRow(card,"上传所选到电脑",C_ACCENT,()->{dismiss(mask);uploadSelectedLocal();});
            menuRow(card,"取消",C_MUTED,()->dismiss(mask));
        }
        void chooseLocalFolder(final String title,final java.util.function.Consumer<String> chosen){
            final FrameLayout mask=dialog();final LinearLayout card=card(mask);title(card,title,"选择手机里的目标文件夹");
            final TextView pv=new TextView(act);pv.setTextColor(C_MUTED);pv.setTextSize(12);pv.setPadding(0,dp(6),0,dp(4));card.addView(pv);
            final LinearLayout box=new LinearLayout(act);box.setOrientation(LinearLayout.VERTICAL);ScrollView sv=new ScrollView(act);sv.addView(box,new ScrollView.LayoutParams(-1,-2));card.addView(sv,new LinearLayout.LayoutParams(-1,dp(290)));
            final ArrayList<String> ids=new ArrayList<>(),names=new ArrayList<>();ids.add(local.rootId(localTree));names.add(localTreeName);
            final Runnable[] load=new Runnable[1];
            load[0]=()->{
                final String id=ids.get(ids.size()-1);StringBuilder sb=new StringBuilder();for(int i=0;i<names.size();i++){if(i>0)sb.append("/");sb.append(names.get(i));}pv.setText(sb.toString());box.removeAllViews();
                new Thread(()->{try{final List<Entry> es=local.children(localTree,id);ui.post(()->{if(closed||!masks.contains(mask))return;box.removeAllViews();int n=0;for(final Entry e:es){if(!e.dir)continue;n++;TextView row=new TextView(act);row.setText("▸  "+e.name);row.setTextColor(C_TEXT);row.setTextSize(14);row.setPadding(dp(4),dp(10),dp(4),dp(10));row.setOnClickListener(v->{ids.add(e.docId);names.add(e.name);load[0].run();});box.addView(row);}if(n==0){TextView em=new TextView(act);em.setText("没有子文件夹");em.setTextColor(C_MUTED);em.setTextSize(12);em.setPadding(0,dp(8),0,0);box.addView(em);}});}catch(final Exception e){ui.post(()->{if(closed||!masks.contains(mask))return;box.removeAllViews();TextView err=new TextView(act);err.setText("读取失败："+reason(e));err.setTextColor(C_ERROR);box.addView(err);});}},"fm-lfold").start();
            };
            LinearLayout nav=new LinearLayout(act);TextView up=actBtn("上一级",C_INPUT_BG,C_TEXT);up.setOnClickListener(v->{if(ids.size()>1){ids.remove(ids.size()-1);names.remove(names.size()-1);load[0].run();}});nav.addView(up);card.addView(nav);
            buttons(card,okBtn("选择此文件夹",C_ACCENT,Color.WHITE,()->{String target=ids.get(ids.size()-1);dismiss(mask);chosen.accept(target);}),okBtn("取消",C_INPUT_BG,C_TEXT,()->dismiss(mask)));
            load[0].run();
        }
        boolean localDescendant(Uri tree,String rootId,String target)throws Exception{if(rootId.equals(target))return true;for(Entry e:local.children(tree,rootId))if(e.dir&&localDescendant(tree,e.docId,target))return true;return false;}
        void localCopyMove(final boolean move,final String dest){
            final List<String> list=new ArrayList<>(selected);final String srcParent=currentLocalId();final Uri tree=localTree;
            new Thread(()->{int done=0;try{for(String n:list){Entry e=null;for(Entry x:local.children(tree,srcParent))if(x.name.equals(n)){e=x;break;}if(e==null)continue;if(move&&e.dir&&localDescendant(tree,e.docId,dest))throw new IOException("不能移动到自身的子文件夹");local.copyContent(tree,e.docId,e.name,dest,move);done++;}final int count=done;ui.post(()->{if(!closed){act.toast(move?"已移动 "+count+" 项":"已复制 "+count+" 项");selected.clear();refreshLocal();}});}catch(final Exception e){ui.post(()->{if(!closed){act.toast("操作失败："+reason(e));refreshLocal();}});}},"fm-local-copy").start();
        }
        String docIdFor(String name)throws Exception{List<Entry> es=local.children(localTree,currentLocalId());for(Entry e:es)if(e.name.equals(name))return e.docId;throw new FileNotFoundException(name);}
        void pickLocalTree(){if(closed)return;pickPurpose=PICK_LOCAL;Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);try{act.startActivityForResult(i,PICK_LOCAL);}catch(Exception e){act.toast("无法打开手机文件夹");}}
        void pickUploadFiles(){if(!connected()){act.toast("还没有连上电脑");return;}if(remotePath.isEmpty()){act.toast("请先进入电脑上要保存到的文件夹");return;}pickPurpose=PICK_UPLOADS;Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT);i.addCategory(Intent.CATEGORY_OPENABLE);i.setType("*/*");i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true);i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);try{act.startActivityForResult(i,PICK_UPLOADS);}catch(Exception e){act.toast("无法打开手机文件");}}
        void pickUploadFolder(){if(!connected()){act.toast("还没有连上电脑");return;}if(remotePath.isEmpty()){act.toast("请先进入电脑上要保存到的文件夹");return;}pickPurpose=PICK_FOLDER;Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);try{act.startActivityForResult(i,PICK_FOLDER);}catch(Exception e){act.toast("无法打开手机文件夹");}}
        void pickDownloadDest(){if(selected.isEmpty()){act.toast("先勾选要下载的电脑文件或文件夹");return;}if(!connected()){act.toast("还没有连上电脑");return;}pickPurpose=PICK_DOWN;Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);try{act.startActivityForResult(i,PICK_DOWN);}catch(Exception e){act.toast("无法选择手机保存位置");}}
        public void onActivityResult(int request,int result,Intent data){
            if(closed)return;
            if(request!=PICK_LOCAL&&request!=PICK_UPLOADS&&request!=PICK_FOLDER&&request!=PICK_DOWN)return;
            if(request==PICK_LOCAL){pickLocalTreeResult(result,data);return;}
            if(result!=Activity.RESULT_OK||data==null)return;
            final int take=data.getFlags()&(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            try{
                if(request==PICK_UPLOADS){
                    if(!connected()){act.toast("还没有连上电脑");return;}
                    if(data.getClipData()!=null){ClipData c=data.getClipData();for(int k=0;k<c.getItemCount();k++){Uri u=c.getItemAt(k).getUri();if(u==null)continue;try{act.getContentResolver().takePersistableUriPermission(u,Intent.FLAG_GRANT_READ_URI_PERMISSION);}catch(Exception ignored){}addUploadUri(u);}}
                    else if(data.getData()!=null)addUploadUri(data.getData());
                    beginQueue();
                }else if(request==PICK_FOLDER){
                    Uri tree=data.getData();if(tree==null)return;try{act.getContentResolver().takePersistableUriPermission(tree,Intent.FLAG_GRANT_READ_URI_PERMISSION);}catch(Exception ignored){}
                    final String base=local.name(local.docUri(tree,local.rootId(tree)));final String parent=remotePath;final Uri t=tree;
                    new Thread(()->{try{Task root=new Task();root.dir="mkdir";root.name=base;root.remoteParent=parent;addTask(root);scanUploadTree(t,local.rootId(t),Names.join(parent,base));ui.post(this::beginQueue);}catch(final Exception e){ui.post(()->{if(!closed)act.toast("读取所选文件夹失败："+reason(e));});}},"fm-scan-up").start();
                }else if(request==PICK_DOWN){
                    Uri tree=data.getData();if(tree==null)return;act.getContentResolver().takePersistableUriPermission(tree,take);
                    final List<String> names=new ArrayList<>(selected);final List<Entry> snap=new ArrayList<>(entries);final String base=remotePath;
                    new Thread(()->{try{for(String n:names){Entry e=null;for(Entry x:snap)if(x.name.equals(n)){e=x;break;}if(e==null)continue;enqueueDownload(e,Names.join(base,n),tree,local.rootId(tree));}ui.post(()->{if(!closed){selected.clear();renderList();beginQueue();}});}catch(final Exception e){ui.post(()->{if(!closed)act.toast("准备下载失败："+reason(e));});}},"fm-scan-down").start();
                }
            }catch(final Exception e){act.toast("选择位置失败："+reason(e));}
        }
        void pickLocalTreeResult(int result,Intent data){
            if(result!=Activity.RESULT_OK||data==null||data.getData()==null)return;
            try{Uri tree=data.getData();int take=data.getFlags()&(Intent.FLAG_GRANT_READ_URI_PERMISSION);act.getContentResolver().takePersistableUriPermission(tree,take|Intent.FLAG_GRANT_READ_URI_PERMISSION);
                localTree=tree;String rootDoc=local.rootId(tree);String nm=local.name(local.docUri(tree,rootDoc));if(nm==null||nm.equals("未命名"))nm="手机存储";
                localIds.clear();localNames.clear();localIds.add(rootDoc);localNames.add(nm);
                prefs.edit().putString("fm_local_tree",tree.toString()).apply();mode="local";updateHeader();buildActions();refreshLocal();
            }catch(Exception e){act.toast("无法访问所选手机文件夹："+reason(e));}
        }
        void addUploadUri(Uri u){String name=local.name(u);Task t=new Task();t.dir="up";t.name=name;t.sourceUri=u;t.size=Math.max(0,local.size(u));t.remoteParent=remotePath;addTask(t);}
        void scanUploadTree(Uri tree,String parentId,String remoteParent)throws Exception{
            List<Entry> es=local.children(tree,parentId);
            for(Entry e:es){
                if(e.dir){Task d=new Task();d.dir="mkdir";d.name=e.name;d.remoteParent=remoteParent;addTask(d);scanUploadTree(tree,e.docId,Names.join(remoteParent,e.name));}
                else{Task t=new Task();t.dir="up";t.name=e.name;t.sourceUri=local.docUri(tree,e.docId);t.size=Math.max(0,e.size);t.remoteParent=remoteParent;addTask(t);}
            }
        }
        void enqueueDownload(Entry e,String path,Uri tree,String parentId)throws Exception{
            if(e.dir){Uri dir=local.createDir(tree,parentId,e.name);String childId=DocumentsContract.getDocumentId(dir);List<Entry> es=remoteList(path);for(Entry k:es)enqueueDownload(k,Names.join(path,k.name),tree,childId);}
            else{Task t=new Task();t.dir="down";t.name=e.name;t.size=e.size;t.sourcePath=path;t.remoteStamp=e.stamp;t.destTree=tree;t.destDocId=parentId;addTask(t);}
        }
        void uploadSelectedLocal(){
            if(!connected()){act.toast("还没有连上电脑");return;}if(remotePath.isEmpty()){act.toast("请先在“电脑”标签进入要保存到的文件夹");return;}
            final List<String> names=new ArrayList<>(selected);final String pid=currentLocalId();final String dest=remotePath;
            new Thread(()->{try{List<Entry> es=local.children(localTree,pid);for(Entry e:es){if(!names.contains(e.name)||e.dir)continue;Task t=new Task();t.dir="up";t.name=e.name;t.sourceUri=local.docUri(localTree,e.docId);t.size=Math.max(0,e.size);t.remoteParent=dest;addTask(t);}ui.post(()->{selected.clear();renderList();beginQueue();});}catch(final Exception e){ui.post(()->act.toast(reason(e)));}},"fm-up-build").start();
        }
        void loadTasks(){try{String raw=prefs.getString("fm_tasks_"+code,"");if(raw.isEmpty())return;JSONArray a=new JSONArray(raw);for(int i=0;i<a.length();i++){Task t=Task.from(a.getJSONObject(i));if(!t.state.equals("done")&&!t.state.equals("canceled")){if(!t.state.equals("failed"))t.state="paused";tasks.add(t);}}}catch(Exception ignored){}}
        void saveTasks(){try{JSONArray a=new JSONArray();synchronized(queueLock){for(Task t:tasks)a.put(t.json());}prefs.edit().putString("fm_tasks_"+code,a.toString()).apply();}catch(Exception ignored){}}
        void addTask(Task t){synchronized(queueLock){tasks.add(t);}saveTasks();ui.post(()->{if(!closed)renderQueue();});}
        void removeDone(){synchronized(queueLock){for(Iterator<Task> it=tasks.iterator();it.hasNext();){Task t=it.next();if(t.state.equals("done")||t.state.equals("canceled")||t.state.equals("failed"))it.remove();}}saveTasks();renderQueue();}
        void beginQueue(){saveTasks();ui.post(()->{if(!closed)renderQueue();});synchronized(queueLock){queueLock.notifyAll();}}
        void queueLoop(){
            while(!closed){
                Task next=null;
                synchronized(queueLock){for(Task t:tasks)if(t.state.equals("queued")&&!t.active){t.active=true;t.state="running";next=t;break;}}
                if(next==null){synchronized(queueLock){try{queueLock.wait(500);}catch(InterruptedException e){return;}}continue;}
                final Task t=next;t.started=System.currentTimeMillis();t.lastTick=0;t.bytes=0;t.error="";
                try{if(t.dir.equals("up")){if(!connected())throw new IOException("未连接电脑");upload(t);}
                    else if(t.dir.equals("mkdir")){if(!connected())throw new IOException("未连接电脑");makeRemoteDir(t);}
                    else{if(!connected())throw new IOException("未连接电脑");download(t);}
                    t.state="done";if(!t.dir.equals("mkdir"))t.done=Math.max(t.done,t.size);
                }catch(final Exception e){if(t.gate.stopped)t.state="canceled";else{t.state="failed";t.error=reason(e);if(linkProblem(e))lost(e);}}
                t.active=false;saveTasks();ui.post(()->{if(!closed)renderQueue();});
            }
        }
        void makeRemoteDir(Task t)throws Exception{JSONObject q=new JSONObject();q.put("op","mkdir");q.put("path",Names.join(t.remoteParent,t.name));try{link.call(q,null,0);}catch(RemoteError e){if(!"exists".equals(e.getMessage()))throw e;}}
        void upload(Task t)throws Exception{
            final Link l=link;if(l==null||!running)throw new IOException("未连接电脑");if(t.sourceUri==null)throw new IOException("没有选择文件");
            final String dest=Names.join(t.remoteParent,t.name);JSONObject b=new JSONObject();b.put("op","begin");b.put("path",dest);b.put("id",t.id);b.put("size",t.size);
            long off=l.call(b,null,0).getLong("offset");if(off>t.size)throw new IOException("远程临时文件不一致");t.done=off;t.bytes=0;
            InputStream in=local.read(t.sourceUri);
            try{skipFully(in,off);byte[] buf=new byte[BLOCK];long pos=off;
                while(pos<t.size){t.gate.check();int want=(int)Math.min(BLOCK,t.size-pos);int n=in.read(buf,0,want);if(n<0)break;if(n==0)continue;
                    JSONObject q=new JSONObject();q.put("op","put");q.put("path",dest);q.put("id",t.id);q.put("size",t.size);q.put("offset",pos);l.call(q,buf,n);pos+=n;t.done=pos;t.bytes+=n;touch(t);}
                if(pos!=t.size)throw new IOException("文件大小发生变化");
            }finally{try{in.close();}catch(Exception ignored){}}
            String sha=sha256Local(t.sourceUri,t.size);t.gate.check();
            JSONObject fq=new JSONObject();fq.put("op","finish");fq.put("path",dest);fq.put("id",t.id);fq.put("size",t.size);fq.put("sha",sha);l.call(fq,null,0);
            t.done=t.size;ui.post(()->{if(!closed&&mode.equals("remote"))listRemote();});
        }
        void skipFully(InputStream in,long n)throws Exception{while(n>0){long k=in.skip(n);if(k<=0){if(in.read()<0)throw new IOException("源文件已变短");k=1;}n-=k;}}
        String sha256Local(Uri uri,long expected)throws Exception{MessageDigest md=MessageDigest.getInstance("SHA-256");InputStream in=local.read(uri);try{byte[] b=new byte[BLOCK];long total=0;int n;while((n=in.read(b))>=0){if(n>0){total+=n;md.update(b,0,n);}if(total>expected)throw new IOException("文件已变大");}if(total!=expected)throw new IOException("文件已变化");return hex(md.digest());}finally{try{in.close();}catch(Exception ignored){}}}
        void download(Task t)throws Exception{
            final Link l=link;if(l==null||!running)throw new IOException("未连接电脑");if(t.destTree==null)throw new IOException("没有保存位置");
            if(t.localDocId.isEmpty()){Uri outU=local.createFile(t.destTree,t.destDocId,t.name);t.localDocId=DocumentsContract.getDocumentId(outU);t.localUri=outU.toString();saveTasks();}
            Uri outU=Uri.parse(t.localUri);long localSize=local.docSize(t.destTree,t.localDocId);if(localSize<0)localSize=0;if(localSize>t.size)throw new IOException("手机文件大小超过远程文件");
            t.done=localSize;t.bytes=0;long pos=localSize;byte[] buf=new byte[BLOCK];OutputStream out=local.write(outU,"wa");
            try{while(pos<t.size){t.gate.check();JSONObject q=new JSONObject();q.put("op","get");q.put("path",t.sourcePath);q.put("offset",pos);q.put("stamp",t.remoteStamp);
                    JSONObject r=l.call(q,buf,0);int n=r.optInt("_n");if(n<=0)throw new IOException("读取远程文件得到空内容");if(pos+n>t.size)throw new IOException("远程文件已变大");
                    out.write(buf,0,n);out.flush();pos+=n;t.done=pos;t.bytes+=n;touch(t);}
            }finally{try{out.close();}catch(Exception ignored){}}
        }
        void touch(final Task t){long now=System.currentTimeMillis();if(now-t.lastTick>=300){t.lastTick=now;ui.post(()->{if(!closed)renderQueue();});}}
        void renderQueue(){
            if(closed)return;List<Task> snap;int pending=0;synchronized(queueLock){snap=new ArrayList<>(tasks);}
            queuePanel.setVisibility(snap.isEmpty()?View.GONE:View.VISIBLE);if(snap.isEmpty())return;
            queueBox.removeAllViews();
            LinearLayout head=new LinearLayout(act);head.setOrientation(LinearLayout.HORIZONTAL);head.setGravity(Gravity.CENTER_VERTICAL);head.setPadding(dp(12),dp(6),dp(8),dp(4));
            TextView ht=new TextView(act);ht.setText("传输队列 · "+snap.size()+" 项");ht.setTextColor(C_TEXT);ht.setTextSize(12);ht.setTypeface(Typeface.DEFAULT_BOLD);head.addView(ht,new LinearLayout.LayoutParams(0,-2,1));
            TextView clr=new TextView(act);clr.setText("清除记录");clr.setTextColor(C_MUTED);clr.setTextSize(11);clr.setPadding(dp(8),dp(4),dp(4),dp(4));clr.setOnClickListener(v->removeDone());head.addView(clr);queueBox.addView(head);
            for(final Task t:snap){
                LinearLayout row=new LinearLayout(act);row.setOrientation(LinearLayout.VERTICAL);row.setPadding(dp(12),dp(5),dp(12),dp(6));
                LinearLayout top=new LinearLayout(act);top.setOrientation(LinearLayout.HORIZONTAL);top.setGravity(Gravity.CENTER_VERTICAL);
                TextView nm=new TextView(act);nm.setTextColor(C_TEXT);nm.setTextSize(12);nm.setSingleLine(true);nm.setEllipsize(TextUtils.TruncateAt.MIDDLE);
                long now=System.currentTimeMillis();double speed=0;if(t.state.equals("running")&&t.bytes>0){long dt=Math.max(1,now-t.started);speed=t.bytes*1000.0/dt;}
                int pc=t.state.equals("done")?100:Names.percent(t.done,t.size);
                String st=t.state.equals("running")?(" · "+pc+"%"+(speed>0?" · "+Names.bytes((long)speed)+"/s":"")):t.state.equals("paused")?" · 已暂停":t.state.equals("done")?" · 已完成":t.state.equals("failed")?" · 失败："+t.error:t.state.equals("canceled")?" · 已取消":" · 等待中";
                nm.setText(t.label()+"  "+t.name+st);top.addView(nm,new LinearLayout.LayoutParams(0,-2,1));
                TextView p=new TextView(act);p.setTextSize(11);p.setPadding(dp(8),dp(4),dp(8),dp(4));
                if(t.state.equals("running")){p.setText("暂停");p.setTextColor(C_MUTED);p.setOnClickListener(v->{t.gate.pause();t.state="paused";renderQueue();saveTasks();});}
                else if(t.state.equals("paused")){p.setText("继续");p.setTextColor(C_ACCENT);p.setOnClickListener(v->{if(t.active){t.gate.resume();t.state="running";renderQueue();saveTasks();}else{t.gate=new Gate();t.state="queued";beginQueue();}});}
                else if(t.state.equals("failed")){p.setText("重试");p.setTextColor(C_ACCENT);p.setOnClickListener(v->retry(t));}
                else if(t.state.equals("queued")){p.setText("取消");p.setTextColor(C_MUTED);p.setOnClickListener(v->{t.state="canceled";saveTasks();renderQueue();});}
                top.addView(p);
                if(!t.state.equals("done")&&!t.state.equals("canceled")&&!t.state.equals("queued")){TextView c=new TextView(act);c.setText("取消");c.setTextColor(C_MUTED);c.setTextSize(11);c.setPadding(dp(8),dp(4),dp(4),dp(4));c.setOnClickListener(v->cancel(t));top.addView(c);}
                row.addView(top);
                if(!t.dir.equals("mkdir")){ProgressBar pb=new ProgressBar(act,null,android.R.attr.progressBarStyleHorizontal);pb.setMax(100);pb.setProgress(pc);row.addView(pb,new LinearLayout.LayoutParams(-1,dp(5)));}
                queueBox.addView(row);
            }
        }
        void retry(Task t){if(t.active)return;synchronized(queueLock){t.gate=new Gate();t.error="";t.state="queued";}beginQueue();}
        void cancel(final Task t){if(t.state.equals("done")||t.state.equals("canceled"))return;t.state="canceled";t.gate.stop();
            final String doc=t.localDocId;final Uri tree=t.destTree;
            if(t.dir.equals("down")&&!doc.isEmpty()&&tree!=null){t.localDocId="";t.localUri="";new Thread(()->{try{local.delete(tree,doc);}catch(Exception ignored){}},"fm-del-part").start();}
            if(t.dir.equals("up")){final String dest=Names.join(t.remoteParent,t.name);final Link l=link;if(l!=null&&running)new Thread(()->{try{JSONObject q=new JSONObject();q.put("op","abort");q.put("path",dest);q.put("id",t.id);q.put("size",t.size);l.call(q,null,0);}catch(Exception ignored){}},"fm-abort").start();}
            saveTasks();renderQueue();
        }
        public boolean back(){
            if(!masks.isEmpty()){dismiss(masks.get(masks.size()-1));return true;}
            if(!selected.isEmpty()){selected.clear();renderList();updateHeader();return true;}
            if(mode.equals("remote")&&!remotePath.isEmpty()){goUp();return true;}
            if(mode.equals("local")){
                if(localIds.size()>1){goUp();return true;}
                switchMode("remote");return true;
            }
            closeAll();return true;
        }
        void closeAll(){if(closed)return;closed=true;synchronized(queueLock){for(Task t:tasks)if(t.state.equals("running")){t.gate.pause();t.state="paused";}saveTasks();queueLock.notifyAll();}running=false;connecting=false;closeLink();for(FrameLayout m:new ArrayList<>(masks))dismiss(m);if(act.root!=null)act.root.removeView(overlay);if(act.fileManager==this){act.fileManager=null;act.updatePipParams();}}
    }
}
