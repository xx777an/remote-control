package cn.xjann.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.MediaCodec;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.text.InputType;
import android.util.Base64;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.DataInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.PBEKeySpec;
import javax.crypto.spec.SecretKeySpec;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

public final class MainActivity extends Activity {
    static String srvBase = "", srvDirectory = "", srvDirToken = "", srvAccount = "", srvRelayHost = "", srvGatewayFp = "", srvUpdateAndroid = "", srvTlsFp = "", serverStatusText = "未配置服务器：当前为局域网模式", serverError = "";
    static int srvRelayPort = 9450;
    static final String PREFS = "yuankong";
    static final String KEY_ALIAS = "yuankong_local_aes";
    static int C_BG, C_DARK, C_TEXT, C_MUTED, C_ACCENT;
    static int C_CARD, C_INPUT_BG, C_INPUT_HINT, C_SUB, C_BORDER, C_DIVIDER, C_CHIP, C_KEY_BG, C_KEY_ACCENT_BG;
    static int C_ACCENT_SOFT, C_PANEL_SOFT, C_LOCK_BG, C_ERROR, C_OVERLAY, C_PANEL_BG, C_MENU_BG, C_BAR_BG, C_KB_BG, C_TRIGGER_BG;
    boolean isDark;
    int themeMode;
    boolean pendingTheme;

    final Handler ui = new Handler(Looper.getMainLooper());
    SharedPreferences prefs;
    FrameLayout root;
    AspectSurfaceView surface;
    TouchView touch;
    View panel;
    LinearLayout toolbar, controlBody, historyList, keyRow, displaySection;
    ScrollView controlPanel;
    View panelScrim;
    JSONArray displayList = new JSONArray();
    int currentDisplayOutput = -1;
    String clientCodecs = "h264", clientHdrCodecs = "", negotiatedCodec = "h264";
    volatile boolean hostPointer = false;
    volatile float targetRefresh = 60f;
    volatile SSLSocket cursorSocket;
    final java.util.concurrent.ConcurrentHashMap<Integer, CursorShape> cursorShapes = new java.util.concurrent.ConcurrentHashMap<>();
    volatile CursorShape cursorShape = null;
    volatile boolean cursorVisible = true;
    static final int CURS_DEFAULT_ID = 0x44454654;
    static class CursorShape { android.graphics.Bitmap bmp; int hx, hy; boolean outline;
        CursorShape(android.graphics.Bitmap b,int x,int y){bmp=b;hx=x;hy=y;}
        CursorShape(android.graphics.Bitmap b,int x,int y,boolean o){bmp=b;hx=x;hy=y;outline=o;} }
    LinearLayout bottomBar, keyBar, pcKeyboard;
    boolean pcShift, pcCtrl, pcAlt, pcWin;
    boolean pcShiftLock, pcCtrlLock, pcAltLock, pcWinLock;
    java.util.List<TextView> pcModList = new java.util.ArrayList<TextView>();
    TextView pcHint, pcLockBtn;
    boolean pcLockOn;
    HorizontalScrollView keyScroll;
    TextView status, accountLabel, connLabel, mouseToggle, deviceLabel;
    final java.util.Set<String> onlineCodes = java.util.Collections.synchronizedSet(new java.util.HashSet<String>());
    boolean presenceRunning;
    LinearLayout netBar;
    TextView[] netVals;
    volatile double rttMs = 0;
    long relaySinceMs, lastUdpRetryMs;
    int udpRecoverTries;
    volatile long sessionStartMs = 0;
    volatile boolean switchingStream;
    volatile String activeHost, activeCode;
    volatile int activePort;
    boolean toolbarTucked, dockLeft, showNetBar = true;
    float viewZoom = 1f, viewPanX = 0f, viewPanY = 0f;
    Button accountBtn, triggerBtn;
    EditText hostEdit, portEdit, codeEdit, pwdEdit, keyEdit;
    JSONArray history = new JSONArray();
    volatile MobileFiles.Screen fileManager;
    volatile MobileClipboard.Session clipboard;
    volatile boolean clipboardOn;
    TextView clipToggle;
    volatile MobileAudio.Session audioSession;
    volatile boolean audioOn;
    volatile boolean privacyOn, lockOn;
    boolean inPip;
    volatile PrivacyLink privacyLink;
    TextView privacyToggle, lockOnToggle;
    TextView audioToggle;

    volatile boolean connected, streamRunning, pointerMode;
    volatile SSLSocket loginSocket, streamSocket, inputSocket;
    volatile String token;
    String updatePromptedSession;
    String deviceName;
    volatile int videoW,videoH;
    Thread streamThread;
    volatile VideoSource videoSource;

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        AppLog.init(this);
        AppLog.i("app", "onCreate version=" + installedApp().versionName);
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        loadServerPrefs(prefs);
        showNetBar = prefs.getBoolean("show_netbar", true);
        applyTheme();
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        try {
            android.view.Display dm = getDisplay();
            if (dm != null) {
                android.view.Display.Mode best = dm.getMode();
                for (android.view.Display.Mode mo : dm.getSupportedModes())
                    if (mo.getRefreshRate() > best.getRefreshRate() + 0.1f) best = mo;
                targetRefresh = best.getRefreshRate();
                WindowManager.LayoutParams lp = getWindow().getAttributes();
                lp.preferredDisplayModeId = best.getModeId();
                lp.preferredRefreshRate = best.getRefreshRate();
                try { lp.setFrameRateBoostOnTouchEnabled(true); } catch (Throwable ignored2) {}
                try { lp.setFrameRatePowerSavingsBalanced(false); } catch (Throwable ignored2) {}
                getWindow().setAttributes(lp);
                try { getWindow().setFrameRateBoostOnTouchEnabled(true); } catch (Throwable ignored2) {}
            }
        } catch (Throwable ignored) {}
        setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
        root = new FrameLayout(this);
        root.setBackgroundColor(C_BG);
        setContentView(root);
        root.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
            public android.view.WindowInsets onApplyWindowInsets(View v, android.view.WindowInsets insets) {
                v.setPadding(0, insets.getSystemWindowInsetTop(), 0, insets.getSystemWindowInsetBottom());
                return insets;
            }
        });
        surface = new AspectSurfaceView(this);
        root.addView(surface, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
        touch = new TouchView(this);
        root.addView(touch, new FrameLayout.LayoutParams(-1, -1));
        hostEdit = new EditText(this); hostEdit.setText(prefs.getString("last_host", ""));
        portEdit = new EditText(this); portEdit.setText(prefs.getString("last_port", "9460"));
        codeEdit = new EditText(this); codeEdit.setText(prefs.getString("last_code", ""));
        pwdEdit = new EditText(this);
        panel = buildHome();
        root.addView(panel, new FrameLayout.LayoutParams(-1, -1));
        toolbar = buildControls();
        toolbar.setVisibility(View.GONE);
        root.addView(toolbar, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.START));
        int drawerW = Math.min(dp(196), (int) (getResources().getDisplayMetrics().widthPixels * 0.56f));
        panelScrim = new View(this);
        panelScrim.setBackgroundColor(Color.TRANSPARENT);
        panelScrim.setClickable(true);
        panelScrim.setOnClickListener(v -> hideSidePanel());
        panelScrim.setVisibility(View.GONE);
        root.addView(panelScrim, new FrameLayout.LayoutParams(-1, -1));
        root.addView(controlPanel, new FrameLayout.LayoutParams(drawerW, -1, Gravity.TOP | Gravity.END));
        controlPanel.setVisibility(View.GONE);
        setupFloating();
        connLabel = new TextView(this);
        connLabel.setVisibility(View.GONE);
        connLabel.setTextSize(14); connLabel.setTextColor(Color.WHITE);
        connLabel.setPadding(dp(18),dp(12),dp(18),dp(12)); connLabel.setBackground(bg(0xCC181818,12));
        connLabel.setOnClickListener(v -> { if (recovery.pending()) disconnect("已取消重连"); });
        root.addView(connLabel, new FrameLayout.LayoutParams(-2,-2,Gravity.CENTER));
        netBar = new LinearLayout(this);
        netBar.setOrientation(LinearLayout.HORIZONTAL); netBar.setGravity(Gravity.CENTER_VERTICAL);
        netBar.setBackground(bg(0x73000000, 12)); netBar.setPadding(dp(3), dp(2), dp(3), dp(2));
        int[] widths = {46, 44, 62, 40, 44, 36, 62, 30};
        netVals = new TextView[8];
        for (int i = 0; i < 8; i++) {
            TextView val = new TextView(this);
            val.setText(i == 1 ? "—·—" : "—"); val.setTextColor(Color.WHITE); val.setTextSize(8);
            val.setGravity(Gravity.CENTER); val.setSingleLine(true);
            val.setLayoutParams(new LinearLayout.LayoutParams(dp(widths[i]), -2));
            netVals[i] = val;
            netBar.addView(val);
        }
        netBar.setVisibility(View.GONE);
        FrameLayout.LayoutParams nbp = new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        nbp.setMargins(0, dp(6), 0, 0);
        root.addView(netBar, nbp);
        bottomBar = buildBottomBar();
        bottomBar.setVisibility(View.GONE);
        root.addView(bottomBar, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
        pcKeyboard = buildPcKeyboard();
        pcKeyboard.setVisibility(View.GONE);
        root.addView(pcKeyboard, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
        touch.setListener(new TouchView.Listener() {
            public void move(int nx, int ny) { sendInput("p " + nx + " " + ny); }
            public void relative(int dx, int dy) { sendInput("r " + dx + " " + dy); }
            public void button(int btn, boolean down) { sendInput("b " + btn + (down ? " d" : " u")); }
            public void tap(int nx, int ny) { sendInput("p " + nx + " " + ny); sendInput("b 0 d"); sendInput("b 0 u"); }
            public void rightClick(int nx, int ny) {
                if (nx != 0 || ny != 0) sendInput("p " + nx + " " + ny);
                sendInput("b 1 d"); sendInput("b 1 u");
            }
        });
        loadHistory();
        touch.pointerMode = pointerMode;
        applySystemBars();
        detectDecoderCaps();
        monitorNetwork();
        startPresence();
    }

    int dp(int v) { return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics())); }
    String codecLabel() {
        if ("av1".equals(negotiatedCodec)) return "AV1";
        if ("hevc".equals(negotiatedCodec)) return "HEVC";
        return "H264";
    }
    void setNet(String... vals) {
        if (netVals == null) return;
        for (int i = 0; i < netVals.length; i++) netVals[i].setText(i < vals.length ? vals[i] : "—");
    }
    GradientDrawable bg(int color, float radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color); g.setCornerRadius(dp((int) radius));
        return g;
    }
    GradientDrawable outline(int color, float radius, int stroke) {
        GradientDrawable g = bg(color, radius);
        g.setStroke(dp(1), stroke);
        return g;
    }
    LinearLayout.LayoutParams lp(int w, int h, float weight) {
        return new LinearLayout.LayoutParams(w >= 0 ? dp(w) : w, h >= 0 ? dp(h) : h, weight);
    }

    boolean systemNight() {
        return (getResources().getConfiguration().uiMode & android.content.res.Configuration.UI_MODE_NIGHT_MASK)
                == android.content.res.Configuration.UI_MODE_NIGHT_YES;
    }
    void applyTheme() {
        themeMode = prefs.getInt("theme_mode", 0);
        boolean dark = themeMode == 2 || (themeMode == 0 && systemNight());
        applyPalette(dark);
    }
    void applyPalette(boolean dark) {
        isDark = dark;
        if (!dark) {
            C_BG = 0xFFF4F6FA; C_DARK = 0xFF1F3A5F; C_TEXT = 0xFF222222; C_MUTED = 0xFF7A8494; C_ACCENT = 0xFF2F7CF6;
            C_CARD = 0xFFFFFFFF; C_INPUT_BG = 0xFFF3F6FA; C_INPUT_HINT = 0xFF9AA6B8; C_SUB = 0xFF5B6B80;
            C_BORDER = 0xFFD9E3F2; C_DIVIDER = 0xFFE8EDF4; C_CHIP = 0xFFEFF3F8; C_KEY_BG = 0xFFE9EEF6;
            C_KEY_ACCENT_BG = 0xFFE4EDFB; C_ACCENT_SOFT = 0xFFEAF2FF; C_PANEL_SOFT = 0xFFEEF4FF;
            C_LOCK_BG = 0xFF1F3A5F; C_ERROR = 0xFFD84A4A; C_OVERLAY = 0x99000000; C_PANEL_BG = 0x99FFFFFF;
            C_MENU_BG = 0xCCFFFFFF; C_BAR_BG = 0xF2FFFFFF; C_KB_BG = 0xE6F4F7FB; C_TRIGGER_BG = 0xA61F3A5F;
        } else {
            C_BG = 0xFF000000; C_DARK = 0xFFE8F0FA; C_TEXT = 0xFFE3EAF3; C_MUTED = 0xFF8E9BAD; C_ACCENT = 0xFF5B9BFF;
            C_CARD = 0xFF101418; C_INPUT_BG = 0xFF12171E; C_INPUT_HINT = 0xFF6F7C8E; C_SUB = 0xFFA7B4C6;
            C_BORDER = 0xFF272E38; C_DIVIDER = 0xFF20262E; C_CHIP = 0xFF1A1F26; C_KEY_BG = 0xFF20262E;
            C_KEY_ACCENT_BG = 0xFF172741; C_ACCENT_SOFT = 0xFF172741; C_PANEL_SOFT = 0xFF172741;
            C_LOCK_BG = 0xFF2F5C96; C_ERROR = 0xFFFF7A7A; C_OVERLAY = 0xB3000000; C_PANEL_BG = 0xCC000000;
            C_MENU_BG = 0xCC0C1014; C_BAR_BG = 0xF2000000; C_KB_BG = 0xF2000000; C_TRIGGER_BG = 0xCC26344A;
        }
    }
    static final String APK_MIME="application/vnd.android.package-archive";
    static final android.net.Uri APK_URI=android.net.Uri.parse("content://cn.xjann.remote.update/remote.apk");
    // Only the system installer receives a temporary read grant for this one file.
    public static final class UpdateProvider extends android.content.ContentProvider {
        static java.io.File file(android.content.Context c){return new java.io.File(c.getCacheDir(),"verified-update.apk");}
        public boolean onCreate(){return true;}
        public String getType(android.net.Uri uri){return APK_URI.equals(uri)?APK_MIME:null;}
        public android.os.ParcelFileDescriptor openFile(android.net.Uri uri,String mode)throws java.io.FileNotFoundException{
            if(!APK_URI.equals(uri)||!"r".equals(mode))throw new java.io.FileNotFoundException();
            return android.os.ParcelFileDescriptor.open(file(getContext()),android.os.ParcelFileDescriptor.MODE_READ_ONLY);
        }
        public android.database.Cursor query(android.net.Uri uri,String[] cols,String where,String[] args,String order){
            if(!APK_URI.equals(uri))return null;
            if(cols==null)cols=new String[]{"_display_name","_size"};
            android.database.MatrixCursor c=new android.database.MatrixCursor(cols);
            android.database.MatrixCursor.RowBuilder row=c.newRow();
            for(String k:cols){if("_display_name".equals(k))row.add("yuankong-mobile.apk");
                else if("_size".equals(k))row.add(file(getContext()).length());else row.add(null);}
            return c;
        }
        public android.net.Uri insert(android.net.Uri uri,android.content.ContentValues v){throw new UnsupportedOperationException();}
        public int update(android.net.Uri uri,android.content.ContentValues v,String s,String[] a){throw new UnsupportedOperationException();}
        public int delete(android.net.Uri uri,String s,String[] a){throw new UnsupportedOperationException();}
    }
    android.content.pm.PackageInfo installedApp() {
        try {return getPackageManager().getPackageInfo(getPackageName(),android.content.pm.PackageManager.GET_SIGNATURES);}
        catch(android.content.pm.PackageManager.NameNotFoundException e){throw new IllegalStateException(e);}
    }
    static long buildCode(android.content.pm.PackageInfo p){
        return android.os.Build.VERSION.SDK_INT>=28?p.getLongVersionCode():p.versionCode;
    }
    volatile FrameLayout updateOverlay;
    TextView updateText, updateAction, updateClose;
    Release pendingInstall;
    boolean updateLive(FrameLayout ov){return ov==updateOverlay && !isFinishing() && !isDestroyed();}
    void closeUpdate(){
        FrameLayout ov=updateOverlay;updateOverlay=null;pendingInstall=null;
        if(ov!=null)root.removeView(ov);
    }
    void updateMessage(String text){
        updateText.setText(text);updateClose.setText("关闭");updateAction.setVisibility(View.GONE);
    }
    void updateButton(String label,Runnable go){
        updateAction.setText(label);updateAction.setVisibility(View.VISIBLE);
        updateAction.setOnClickListener(v -> go.run());
    }
    void checkUpdate(){
        if(updateOverlay!=null || connected)return;
        final FrameLayout ov=updateOverlay=dialogOverlay();
        LinearLayout card=dialogCard(ov);
        card.addView(dialogTitle("检查更新",""));
        updateText=new TextView(this);updateText.setTextColor(C_TEXT);updateText.setTextSize(14);
        updateText.setPadding(0,dp(14),0,dp(18));updateText.setLineSpacing(dp(3),1);
        updateText.setMaxHeight(dp(240));updateText.setMovementMethod(new android.text.method.ScrollingMovementMethod());
        updateText.setText("正在检查更新…");card.addView(updateText,lp(-1,-2,0));
        LinearLayout row=new LinearLayout(this);card.addView(row);
        updateAction=dialogButton("立即更新",C_ACCENT,Color.WHITE);updateAction.setVisibility(View.GONE);
        LinearLayout.LayoutParams yes=lp(0,44,1);yes.rightMargin=dp(10);row.addView(updateAction,yes);
        updateClose=dialogButton("取消",C_CHIP,C_DARK);row.addView(updateClose,lp(0,44,1));
        updateClose.setOnClickListener(v -> closeUpdate());
        new Thread(() -> {
            try {
                Release r=Release.current();android.content.pm.PackageInfo local=installedApp();
                ui.post(() -> {
                    if(!updateLive(ov))return;
                    if(!Release.newer(r.code,buildCode(local))){
                        updateMessage("当前已是最新版本（"+local.versionName+"）。");return;
                    }
                    updateText.setText("发现新版本 "+r.name+"（当前 "+local.versionName+"）\n\n"+r.notes);
                    updateClose.setText("稍后");updateButton("立即更新",()->downloadUpdate(ov,r));
                });
            }catch(Exception e){ui.post(()->{if(updateLive(ov))updateMessage(e instanceof java.io.IOException?
                "检查更新失败，请检查网络后重试。":"更新信息校验失败，已停止更新。");});}
        },"check-update").start();
    }
    void downloadUpdate(FrameLayout ov,Release r){
        updateAction.setVisibility(View.GONE);updateClose.setText("取消");updateText.setText("正在下载…");
        new Thread(() -> {
            java.io.File tmp=null;
            try{
                byte[] data=r.download(percent -> {
                    if(ov!=updateOverlay)throw new java.io.InterruptedIOException();
                    ui.post(()->{if(updateLive(ov))updateText.setText("正在下载  "+percent+"%");});
                });
                tmp=java.io.File.createTempFile("remote-",".apk",getCacheDir());
                try(java.io.FileOutputStream out=new java.io.FileOutputStream(tmp)){out.write(data);}
                android.content.pm.PackageInfo local=installedApp();
                android.content.pm.PackageInfo pkg=getPackageManager().getPackageArchiveInfo(tmp.getPath(),android.content.pm.PackageManager.GET_SIGNATURES);
                if(pkg==null || !getPackageName().equals(pkg.packageName) || !r.name.equals(pkg.versionName) ||
                   buildCode(pkg)!=r.code || !Release.newer(r.code,buildCode(local)) || local.signatures==null ||
                   local.signatures.length!=1 || !java.util.Arrays.equals(local.signatures,pkg.signatures))throw new SecurityException();
                final java.io.File verified=tmp;
                ui.post(()->{
                    if(!updateLive(ov)){verified.delete();return;}
                    if(!verified.renameTo(UpdateProvider.file(this))){verified.delete();updateMessage("无法保存更新包。");return;}
                    offerInstall(r);
                });tmp=null;
            }catch(Exception e){ui.post(()->{if(updateLive(ov))updateMessage(e instanceof java.io.IOException?
                "下载失败，请检查网络和剩余空间。":"安装包校验失败，已停止安装。");});}
            finally{if(tmp!=null)tmp.delete();}
        },"download-update").start();
    }
    void offerInstall(Release r){
        try{
            if(!getPackageManager().canRequestPackageInstalls()){
                updateText.setText("更新包已校验。请在系统设置中允许「远控」安装应用，返回后确认安装。");
                updateButton("前往设置",()->{
                    try{pendingInstall=r;startActivityForResult(new android.content.Intent(
                        android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,android.net.Uri.parse("package:"+getPackageName())),470);}
                    catch(RuntimeException e){pendingInstall=null;updateMessage("请在系统设置中允许「远控」安装应用。");}
                });return;
            }
            android.content.Intent i=new android.content.Intent(android.content.Intent.ACTION_VIEW);
            i.setDataAndType(APK_URI,APK_MIME);i.addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(i);closeUpdate();
        }catch(RuntimeException e){updateMessage("无法打开系统安装界面，请重新检查更新。");}
    }
    @Override protected void onActivityResult(int request,int result,android.content.Intent data){
        super.onActivityResult(request,result,data);
        if(fileManager!=null && request>=5101 && request<=5104){fileManager.onActivityResult(request,result,data);return;}
        if(request==470 && pendingInstall!=null && updateOverlay!=null){
            Release r=pendingInstall;pendingInstall=null;offerInstall(r);
        }
    }
    static String normalizeServerUrl(String value) {
        value = value == null ? "" : value.trim();
        while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
        if (value.isEmpty()) return "";
        if (!value.contains("://")) value = "https://" + value;
        if (!value.startsWith("http://") && !value.startsWith("https://")) throw new IllegalArgumentException("服务器地址必须以 http:// 或 https:// 开头");
        return value;
    }
    static final class ServerInvite {
        String url = "", token = "", fp = "";
    }
    static String decodeInvitePart(String part) throws Exception {
        String s = part == null ? "" : part;
        while (s.length() % 4 != 0) s += "=";
        return new String(Base64.decode(s, Base64.URL_SAFE | Base64.NO_WRAP), StandardCharsets.UTF_8);
    }
    static ServerInvite parseServerInvite(String value) throws Exception {
        String text = value == null ? "" : value.trim();
        if (!text.startsWith("yk1.")) return null;
        String[] parts = text.split("\\.", -1);
        if (parts.length != 4) throw new IllegalArgumentException("邀请码格式无效");
        ServerInvite inv = new ServerInvite();
        inv.url = decodeInvitePart(parts[1]).trim();
        inv.token = decodeInvitePart(parts[2]).trim();
        inv.fp = parts[3].trim().toLowerCase();
        if (!inv.url.startsWith("http://") && !inv.url.startsWith("https://")) throw new IllegalArgumentException("邀请码中的服务器地址无效");
        if (!inv.fp.isEmpty() && !inv.fp.matches("[0-9a-f]{64}")) throw new IllegalArgumentException("邀请码中的证书指纹无效");
        return inv;
    }
    static void configureServerConnection(HttpURLConnection c, final String fp) throws Exception {
        if (!(c instanceof javax.net.ssl.HttpsURLConnection) || fp == null || fp.isEmpty()) return;
        final String expected = fp.toLowerCase();
        SSLContext ctx = SSLContext.getInstance("TLS");
        X509TrustManager tm = new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] chain, String authType) {}
            public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                if (chain == null || chain.length == 0) throw new CertificateException("no cert");
                try {
                    byte[] d = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                    StringBuilder sb = new StringBuilder();
                    for (byte x : d) sb.append(String.format("%02x", x));
                    if (!expected.equals(sb.toString())) throw new CertificateException("untrusted server cert");
                } catch (CertificateException e) { throw e; }
                catch (Exception e) { throw new CertificateException(e); }
            }
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        };
        ctx.init(null, new TrustManager[]{tm}, new SecureRandom());
        javax.net.ssl.HttpsURLConnection h = (javax.net.ssl.HttpsURLConnection)c;
        h.setSSLSocketFactory(ctx.getSocketFactory());
        h.setHostnameVerifier(new HostnameVerifier() { public boolean verify(String host, javax.net.ssl.SSLSession s) { return true; } });
    }
    static HttpURLConnection openServerConnection(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        configureServerConnection(c, srvTlsFp);
        return c;
    }
    static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[8192]; int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        return new String(out.toByteArray(), StandardCharsets.UTF_8);
    }
    static void loadServerPrefs(SharedPreferences p) {
        srvBase = p.getString("server_url", "");
        srvDirectory = p.getString("srv_directory", "");
        srvDirToken = p.getString("srv_dir_token", "");
        srvAccount = p.getString("srv_account", "");
        srvRelayHost = p.getString("srv_relay_host", "");
        srvRelayPort = p.getInt("srv_relay_port", 9450);
        srvGatewayFp = p.getString("srv_gateway_fp", "").toLowerCase();
        srvTlsFp = p.getString("srv_tls_fp", "").toLowerCase();
        srvUpdateAndroid = p.getString("srv_update_android", "");
        serverStatusText = srvBase.isEmpty() ? "未配置服务器：当前为局域网模式" : ("已配置服务器：" + srvBase);
    }
    static void clearServerPrefs(SharedPreferences p) {
        p.edit().remove("server_url").remove("server_token").remove("srv_directory").remove("srv_dir_token")
                .remove("srv_account").remove("srv_relay_host").remove("srv_relay_port")
                .remove("srv_gateway_fp").remove("srv_tls_fp").remove("srv_update_android").apply();
        loadServerPrefs(p);
    }
    static void saveServerConfig(SharedPreferences p, String url, String token) throws Exception {
        ServerInvite inv = parseServerInvite(url);
        String tlsFp = "";
        if (inv != null) {
            url = inv.url;
            if (inv.token != null && !inv.token.isEmpty()) token = inv.token;
            tlsFp = inv.fp == null ? "" : inv.fp;
        }
        String base = normalizeServerUrl(url);
        if (base.isEmpty()) { clearServerPrefs(p); return; }
        String logUrl = base.replaceAll("(?i)(https?://)[^/@]+@", "$1");
        String logHost = logUrl;
        try { java.net.URL lu = new java.net.URL(logUrl); logHost = lu.getHost() + (lu.getPort() > 0 ? ":" + lu.getPort() : ""); } catch (Throwable ignored) {}
        AppLog.i("server", "config start host=" + logHost + " invite=" + (inv != null) + " tlsPin=" + !tlsFp.isEmpty());
        HttpURLConnection c = (HttpURLConnection) new URL(base + "/rtc-config").openConnection();
        configureServerConnection(c, tlsFp);
        c.setConnectTimeout(8000); c.setReadTimeout(8000); c.setUseCaches(false);
        if (token != null && !token.isEmpty()) c.setRequestProperty("X-Rtc-Token", token);
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new java.io.IOException(code == 401 || code == 403 ? "服务器拒绝了访问令牌" : ("服务器返回 HTTP " + code));
            JSONObject o = new JSONObject(readAll(c.getInputStream()));
            if (o.optInt("protocol", 0) != 1) throw new java.io.IOException("服务器配置协议不受支持");
            String dir = o.optString("directory", ""); if (dir.isEmpty()) dir = base + "/rtc-dir";
            String acct = o.optString("account", ""); if (acct.isEmpty()) acct = base + "/rtc-account";
            String host = ""; int port = 9450;
            JSONArray relay = o.optJSONArray("relay");
            if (relay != null) {
                for (int i = 0; i < relay.length(); i++) {
                    String item = relay.optString(i, "").trim();
                    if (item.isEmpty()) continue;
                    int at = item.lastIndexOf(':');
                    if (at > 0 && at < item.length() - 1 && item.substring(at + 1).matches("[0-9]{1,5}")) {
                        host = item.substring(0, at); port = Integer.parseInt(item.substring(at + 1));
                    } else { host = item; port = 9450; }
                    break;
                }
            }
            String gwFp = o.optString("gateway_fp", "").toLowerCase();
            if (!gwFp.isEmpty() && !gwFp.matches("[0-9a-f]{64}")) throw new java.io.IOException("服务器网关证书指纹无效");
            p.edit().putString("server_url", base).putString("server_token", token == null ? "" : token)
                    .putString("srv_directory", dir).putString("srv_dir_token", o.optString("directory_token", ""))
                    .putString("srv_account", acct).putString("srv_relay_host", host)
                    .putInt("srv_relay_port", port).putString("srv_gateway_fp", gwFp).putString("srv_tls_fp", tlsFp)
                    .putString("srv_update_android", o.optString("update_android", "").replaceAll("/+$", "")).apply();
            loadServerPrefs(p);
            AppLog.i("server", "config saved base=" + base + " relay=" + host + ":" + port);
        } finally { c.disconnect(); }
    }
    void showLogDialog() {
        String text = AppLog.readAll();
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextColor(C_TEXT);
        tv.setTextSize(11);
        tv.setTypeface(Typeface.MONOSPACE);
        tv.setTextIsSelectable(true);
        tv.setPadding(dp(14), dp(12), dp(14), dp(12));
        android.widget.ScrollView sv = new android.widget.ScrollView(this);
        sv.setBackgroundColor(C_CARD);
        sv.addView(tv);
        new AlertDialog.Builder(this)
                .setTitle("运行日志")
                .setView(sv)
                .setPositiveButton("复制", (d, w) -> {
                    android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                    cm.setPrimaryClip(android.content.ClipData.newPlainText("yuankong-log", AppLog.readAll()));
                    toast("日志已复制");
                })
                .setNeutralButton("清空", (d, w) -> { AppLog.clear(); toast("日志已清空"); })
                .setNegativeButton("关闭", null)
                .show();
    }
    void showSettingsDialog() {
        final FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        card.addView(dialogTitle("设置", ""));
        TextView sec = new TextView(this);
        sec.setText("外观配色"); sec.setTextColor(C_MUTED); sec.setTextSize(12);
        sec.setPadding(dp(2), dp(12), 0, dp(4)); card.addView(sec);
        String[] labels = {"跟随系统", "白天模式", "夜间模式"};
        int[] modes = {0, 1, 2};
        for (int i = 0; i < labels.length; i++) {
            final int m = modes[i];
            boolean sel = themeMode == m;
            TextView row = new TextView(this);
            String tail = m == 0 ? ("（当前：" + (systemNight() ? "夜间" : "白天") + "）")
                    : (m == 2 ? "（深色）" : "（浅色）");
            row.setText(labels[i] + tail);
            row.setTextSize(14); row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(14), 0, dp(12), 0);
            row.setTextColor(sel ? Color.WHITE : C_DARK);
            row.setBackground(bg(sel ? C_ACCENT : C_CHIP, 12));
            row.setOnClickListener(v -> selectTheme(m, ov));
            LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, dp(46));
            rp.setMargins(0, dp(6), 0, 0);
            card.addView(row, rp);
        }
        TextView tip = new TextView(this);
        tip.setText("跟随系统会随手机的白天/夜间模式自动切换；也可以手动固定一种配色。");
        tip.setTextColor(C_MUTED); tip.setTextSize(11); tip.setPadding(dp(2), dp(10), 0, dp(4));
        card.addView(tip);
        menuSection(card,"自定义服务器（留空 = 仅局域网模式）");
        final EditText sUrl = dialogInput("服务器地址或邀请码（推荐粘贴服务端邀请码）", prefs.getString("server_url",""), false, false);
        card.addView(sUrl, lp(-1, 46, 0));
        final EditText sTok = dialogInput("访问令牌（粘贴邀请码时可留空）", prefs.getString("server_token",""), true, false);
        LinearLayout.LayoutParams stp = new LinearLayout.LayoutParams(-1, dp(46)); stp.setMargins(0, dp(6), 0, 0);
        card.addView(sTok, stp);
        final TextView srvTip = new TextView(this);
        srvTip.setText(serverStatusText); srvTip.setTextColor(C_MUTED); srvTip.setTextSize(11);
        srvTip.setPadding(dp(2), dp(8), dp(2), dp(2)); card.addView(srvTip);
        TextView srvBtn = dialogButton("保存服务器配置", C_ACCENT, Color.WHITE);
        srvBtn.setOnClickListener(v -> {
            final String u = sUrl.getText().toString().trim();
            final String tk = sTok.getText().toString().trim();
            srvTip.setText("正在连接服务器...");
            new Thread(() -> {
                try {
                    if (u.isEmpty()) clearServerPrefs(prefs); else saveServerConfig(prefs, u, tk);
                    ui.post(() -> { toast(u.isEmpty() ? "已清除服务器，当前为局域网模式" : "服务器配置已保存"); root.removeView(ov); recreate(); });
                } catch (Exception ex) {
                    AppLog.e("server", "config failed: " + ex.getClass().getSimpleName() + ": " + ex.getMessage());
                    ui.post(() -> srvTip.setText("配置失败：" + ex.getMessage()));
                }
            }, "server-config").start();
        });
        LinearLayout.LayoutParams sbp = new LinearLayout.LayoutParams(-1, dp(44)); sbp.setMargins(0, dp(8), 0, 0);
        card.addView(srvBtn, sbp);
        menuSection(card,"版本  "+installedApp().versionName);
        TextView check=dialogButton("检查更新",C_ACCENT_SOFT,C_ACCENT);
        check.setOnClickListener(v->{root.removeView(ov);checkUpdate();});
        card.addView(check,lp(-1,44,0));
        TextView logs=dialogButton("查看日志",C_ACCENT_SOFT,C_ACCENT);
        logs.setOnClickListener(v->showLogDialog());
        LinearLayout.LayoutParams logp = new LinearLayout.LayoutParams(-1, dp(44)); logp.setMargins(0, dp(8), 0, 0);
        card.addView(logs, logp);
        TextView close = dialogButton("关闭", C_CHIP, C_DARK);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(-1, dp(44));
        cp.setMargins(0, dp(10), 0, 0);
        close.setOnClickListener(v -> root.removeView(ov));
        card.addView(close, cp);
    }
    void selectTheme(int mode, FrameLayout ov) {
        prefs.edit().putInt("theme_mode", mode).apply();
        root.removeView(ov);
        boolean newDark = mode == 2 || (mode == 0 && systemNight());
        themeMode = mode;
        if (newDark != isDark) recreate();
    }

    View buildHome() {
        FrameLayout wrap = new FrameLayout(this);
        wrap.setBackgroundColor(C_BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(16), dp(18), dp(16), dp(8));
        wrap.addView(col, new FrameLayout.LayoutParams(-1, -1));
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = new TextView(this);
        title.setText("远控");
        title.setTextSize(20); title.setTypeface(Typeface.DEFAULT_BOLD); title.setTextColor(C_DARK);
        header.addView(title, lp(0, -2, 1));
        accountBtn = new Button(this);
        accountBtn.setText("账号"); accountBtn.setAllCaps(false); accountBtn.setTextColor(Color.WHITE);
        accountBtn.setPadding(0, 0, 0, 0); accountBtn.setMinWidth(0); accountBtn.setMinimumWidth(0);
        accountBtn.setBackground(bg(C_ACCENT, 18));
        accountBtn.setOnClickListener(v -> showAccountDialog());
        LinearLayout.LayoutParams alp = lp(84, 38, 0); alp.setMargins(0, 0, dp(6), 0);
        header.addView(accountBtn, alp);
        Button settingsBtn = new Button(this);
        settingsBtn.setText("设置"); settingsBtn.setAllCaps(false); settingsBtn.setTextColor(C_DARK);
        settingsBtn.setTextSize(13); settingsBtn.setPadding(0, 0, 0, 0); settingsBtn.setMinWidth(0); settingsBtn.setMinimumWidth(0);
        settingsBtn.setBackground(outline(C_CARD, 18, C_BORDER));
        settingsBtn.setOnClickListener(v -> showSettingsDialog());
        header.addView(settingsBtn, lp(62, 38, 0));
        col.addView(header);
        accountLabel = new TextView(this);
        accountLabel.setTextColor(C_MUTED); accountLabel.setTextSize(11);
        accountLabel.setPadding(0, dp(2), 0, dp(10));
        col.addView(accountLabel);
        Button other = new Button(this);
        other.setText("＋  连接其他设备"); other.setAllCaps(false); other.setTextColor(C_ACCENT); other.setTextSize(13);
        other.setBackground(outline(C_CARD, 14, C_BORDER));
        other.setOnClickListener(v -> showConnectDialog());
        col.addView(other, lp(-1, 48, 0));
        LinearLayout listHeader = new LinearLayout(this);
        listHeader.setOrientation(LinearLayout.HORIZONTAL); listHeader.setGravity(Gravity.CENTER_VERTICAL);
        listHeader.setPadding(0, dp(12), 0, dp(4));
        TextView label = new TextView(this);
        label.setText("设备列表"); label.setTextColor(C_TEXT); label.setTextSize(13); label.setTypeface(Typeface.DEFAULT_BOLD);
        deviceLabel = label;
        listHeader.addView(label, lp(0, -2, 1));
        RefreshIconView refresh = new RefreshIconView(this, C_DARK, 0, 0);
        refresh.setContentDescription("刷新");
        refresh.setOnClickListener(v -> manualRefresh(refresh));
        listHeader.addView(refresh, lp(36, 36, 0));
        col.addView(listHeader);
        status = new TextView(this);
        status.setText("");
        status.setTextColor(C_MUTED); status.setTextSize(11);
        status.setPadding(dp(2), 0, dp(2), dp(4));
        status.setMinHeight(dp(18));
        status.setMaxLines(2); status.setEllipsize(android.text.TextUtils.TruncateAt.END);
        col.addView(status);
        ScrollView scroll = new ScrollView(this);
        historyList = new LinearLayout(this);
        historyList.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(historyList);
        col.addView(scroll, lp(-1, 0, 1));
        return wrap;
    }

    EditText dialogInput(String hint, String value, boolean password, boolean numeric) {
        EditText e = new EditText(this);
        e.setHint(hint); e.setText(value); e.setSingleLine(true);
        e.setTextSize(14); e.setTextColor(C_TEXT); e.setHintTextColor(C_INPUT_HINT);
        e.setBackground(bg(C_INPUT_BG, 12)); e.setPadding(dp(14), dp(11), dp(14), dp(11));
        if (numeric) e.setInputType(InputType.TYPE_CLASS_NUMBER | (password ? InputType.TYPE_NUMBER_VARIATION_PASSWORD : 0));
        else if (password) e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        return e;
    }
    TextView dialogLabel(String text) {
        TextView t = new TextView(this); t.setText(text); t.setTextColor(C_SUB); t.setTextSize(11);
        t.setPadding(dp(2), dp(6), 0, dp(4)); return t;
    }
    TextView dialogButton(String text, int bgColor, int fgColor) {
        TextView b = new TextView(this); b.setText(text); b.setTextColor(fgColor); b.setTextSize(14);
        b.setGravity(Gravity.CENTER); b.setBackground(bg(bgColor, 12)); b.setPadding(0, dp(11), 0, dp(11));
        b.setOnClickListener(v -> { }); b.setClickable(true); return b;
    }
    FrameLayout dialogOverlay() {
        FrameLayout ov = new FrameLayout(this);
        ov.setTag("dialogOverlay");
        ov.setBackgroundColor(C_OVERLAY); ov.setClickable(true);
        root.addView(ov, new FrameLayout.LayoutParams(-1, -1));
        return ov;
    }
    LinearLayout dialogCard(FrameLayout overlay) {
        LinearLayout card = new LinearLayout(this); card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(bg(C_CARD, 20)); card.setPadding(dp(20), dp(20), dp(20), dp(14));
        card.setClickable(true);
        FrameLayout.LayoutParams clp = new FrameLayout.LayoutParams(
                (int) (getResources().getDisplayMetrics().widthPixels * 0.88f), -2, Gravity.CENTER);
        overlay.addView(card, clp);
        return card;
    }
    TextView dialogTitle(String text, String sub) {
        TextView title = new TextView(this); title.setText(text); title.setTextSize(18);
        title.setTypeface(Typeface.DEFAULT_BOLD); title.setTextColor(C_DARK);
        return title;
    }
    void showConnectDialog() {
        final FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        card.addView(dialogTitle("连接电脑", ""));
        final boolean[] requestMode = {false};
        LinearLayout tabs = new LinearLayout(this); tabs.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams tabsLp = new LinearLayout.LayoutParams(-1, -2); tabsLp.setMargins(0, dp(12), 0, dp(4));
        card.addView(tabs, tabsLp);
        final TextView tabPwd = new TextView(this), tabReq = new TextView(this);
        tabPwd.setText("密码连接"); tabReq.setText("申请连接");
        for (TextView t : new TextView[]{tabPwd, tabReq}) {
            t.setTextSize(13); t.setGravity(Gravity.CENTER); t.setPadding(0, dp(9), 0, dp(9));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, -2, 1);
            p.setMargins(0, 0, dp(4), 0);
            tabs.addView(t, p);
        }
        final TextView tip = new TextView(this);
        tip.setTextColor(C_MUTED); tip.setTextSize(11); tip.setPadding(0, dp(8), 0, dp(6));
        card.addView(tip);
        card.addView(dialogLabel("设备码"));
        final EditText code = dialogInput("9 位设备码", codeEdit.getText().toString(), false, true);
        card.addView(code, new LinearLayout.LayoutParams(-1, -2));
        final LinearLayout pwdBox = new LinearLayout(this); pwdBox.setOrientation(LinearLayout.VERTICAL);
        pwdBox.addView(dialogLabel("电脑密码"));
        final EditText pwd = dialogInput("6 位电脑密码", "", true, true);
        pwdBox.addView(pwd, new LinearLayout.LayoutParams(-1, -2));
        card.addView(pwdBox, new LinearLayout.LayoutParams(-1, -2));
        final TextView err = new TextView(this); err.setTextColor(C_ERROR); err.setTextSize(11);
        err.setPadding(dp(2), dp(8), 0, dp(2)); err.setMinHeight(dp(22)); card.addView(err);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, -2); rp.setMargins(0, dp(8), 0, 0);
        card.addView(row, rp);
        final TextView ok = dialogButton("进入桌面", C_ACCENT, Color.WHITE);
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(44), 1); lp1.setMargins(0, 0, dp(8), 0);
        ok.setLayoutParams(lp1);
        row.addView(ok);
        TextView cancel = dialogButton("取消", C_CHIP, C_DARK);
        cancel.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        cancel.setOnClickListener(v -> root.removeView(ov)); row.addView(cancel);
        Runnable update = () -> {
            boolean req = requestMode[0];
            tabPwd.setBackground(bg(req ? C_CHIP : C_ACCENT, 10));
            tabPwd.setTextColor(req ? C_DARK : Color.WHITE);
            tabReq.setBackground(bg(req ? C_ACCENT : C_CHIP, 10));
            tabReq.setTextColor(req ? Color.WHITE : C_DARK);
            pwdBox.setVisibility(req ? View.GONE : View.VISIBLE);
            tip.setText(req ? "只需输入设备码，向那台电脑发起连接申请；对方点“接受”后即可进入桌面。"
                    : "输入被控电脑上的 9 位设备码和 6 位电脑密码，直接连接。");
            ok.setText(req ? "发起申请" : "进入桌面");
            err.setText("");
        };
        tabPwd.setOnClickListener(v -> { requestMode[0] = false; update.run(); });
        tabReq.setOnClickListener(v -> { requestMode[0] = true; update.run(); });
        update.run();
        ok.setOnClickListener(v -> {
            String c = code.getText().toString().trim();
            if (!c.matches("[0-9]{9}")) { err.setText("请输入 9 位设备码"); return; }
            if (requestMode[0]) {
                codeEdit.setText(c); root.removeView(ov); doRequestConnect(c);
            } else {
                String p = pwd.getText().toString().trim();
                if (!p.matches("[0-9]{6}")) { err.setText("请输入 6 位电脑密码"); return; }
                codeEdit.setText(c); pwdEdit.setText(p); root.removeView(ov); doConnect();
            }
        });
    }
    static final java.util.concurrent.ConcurrentHashMap<String,String> paths=new java.util.concurrent.ConcurrentHashMap<>();
    static final java.util.concurrent.ConcurrentHashMap<String,String> localFound=new java.util.concurrent.ConcurrentHashMap<>();
    static JSONObject directory(String code,boolean slot) throws Exception {
        if (!code.matches("[0-9]{9}")) throw new java.io.IOException("设备码格式不对");
        if(srvDirectory==null || srvDirectory.isEmpty()) throw new java.io.IOException("未配置服务器");
        HttpURLConnection c=openServerConnection(srvDirectory+"/resolve?code="+code+(slot?"&mobile=1":""));
        c.setInstanceFollowRedirects(false); c.setUseCaches(false); c.setConnectTimeout(1500);c.setReadTimeout(1800);
        if(srvDirToken!=null && !srvDirToken.isEmpty()) c.setRequestProperty("X-Dir-Token", srvDirToken);
        try {
            if(c.getResponseCode()!=200)throw new java.io.IOException("设备未上线");
            try(InputStream in=c.getInputStream()){return new JSONObject(readLine(in));}
        } finally {c.disconnect();}
    }
    String resolveHost(String code) throws Exception {
        String lan=localFound.get(code);
        JSONObject info=new JSONObject();
        if(lan==null) {
            try {info=directory(code,false);} catch(Exception ex) {
                probePresence(java.util.Collections.singletonList(code));lan=localFound.get(code);
                if(lan==null)throw ex;
                info.put("address",lan);
            }
        } else info.put("address",lan);
        String v4=info.optString("address"),v6=info.optString("address6");
        if(!v4.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}"))v4="";
        if(!v6.matches("[23][0-9a-fA-F:]{4,38}"))v6="";
        String target=code+"|"+v4+"|"+v6;
        paths.remove(target);return target;
    }
    static String modeOf(String target){return target==null?"":paths.getOrDefault(target,"");}
    static final class VideoRoute {
        final SSLSocket socket;
        final String path;
        VideoRoute(SSLSocket s,String path){socket=s;this.path=path;}
        static String label(String path,boolean udp){
            if(udp)return "UDP";
            if("Relay".equals(path))return "中继";
            return "IPv6".equals(path)?"IPv6":"TCP";
        }
        static String order(String hint){
            if("Relay".equals(hint))return "Relay";
            if("IPv6".equals(hint))return "IPv6 LAN LAN Relay";
            return "LAN LAN IPv6 Relay";
        }
        static long probeDelay(int failures){return Math.min(30000L,5000L<<Math.min(failures,3));}
    }
    static VideoRoute directChannel(String code,String host,String path,int timeout)throws Exception{
        try(SSLSocket test=secureChannel(host,null,timeout)){
            test.setSoTimeout(1400);writeLine(test.getOutputStream(),"ROUTE "+code);
            if(!new JSONObject(readLine(test.getInputStream())).optBoolean("ok"))
                throw new java.io.IOException("wrong device");
        }
        return new VideoRoute(secureChannel(host,null,1600),path);
    }
    static VideoRoute dialRoute(String target)throws Exception {
        String[] p=target.split("\\|",-1);
        if(p.length!=3 || !p[0].matches("[0-9]{9}"))throw new java.io.IOException("设备地址无效");
        String hint=modeOf(target);int lan=0;
        for(String path:VideoRoute.order(hint).split(" ")){
            try{
                VideoRoute link;
                if(path.equals("Relay"))link=new VideoRoute(relaySocket(p[0]),path);
                else {
                    boolean local=path.equals("LAN");String host=local?p[1]:p[2];
                    if(host.isEmpty())continue;
                    int timeout=local?(lan++==0?750:1200):950;
                    link=path.equals(hint)?new VideoRoute(secureChannel(host,null,timeout),path)
                                          :directChannel(p[0],host,path,timeout);
                }
                // The first dial supplies a scheduling hint only. Auxiliary fallbacks cannot rewrite it.
                paths.putIfAbsent(target,path);
                return link;
            }catch(Exception ex){
                if(path.equals("Relay"))throw new java.io.IOException("远程连接失败，请确认被控端在线",ex);
            }
        }
        throw new java.io.IOException("设备不可达");
    }
    static SSLSocket openTls(String target,int port)throws Exception{return dialRoute(target).socket;}
    static SSLSocket relaySocket(String code) throws Exception {
        String slot=directory(code,true).getString("slot");
        if(!slot.matches("[0-9]{10}\\.[a-f0-9]{24}\\.[a-f0-9]{64}")) throw new java.io.IOException("中继凭据无效");
        if(srvRelayHost==null || srvRelayHost.isEmpty()) throw new java.io.IOException("未配置服务器中继");
        return secureChannel(srvRelayHost,"MDIAL "+code+" "+slot,5000);
    }
    EditText hintField(String hint, String value, boolean password) {
        EditText e = new EditText(this);
        e.setHint(hint); e.setText(value); e.setSingleLine(true);
        if (password) e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        return e;
    }

    void refreshHistory() {
        if (historyList == null) return;
        historyList.removeAllViews();
        int total = history.length(), onlineTotal = 0;
        for (int i = 0; i < history.length(); i++) {
            JSONObject o = history.optJSONObject(i);
            if (o != null && onlineCodes.contains(o.optString("code"))) onlineTotal++;
        }
        if (deviceLabel != null) deviceLabel.setText(total == 0 ? "设备列表" : (onlineTotal + " 台在线 · " + total + " 台设备"));
        if (history.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("还没有连接记录，点击上方“连接其他设备”");
            empty.setTextColor(C_MUTED); empty.setGravity(Gravity.CENTER);
            empty.setPadding(0, dp(36), 0, 0);
            historyList.addView(empty);
            return;
        }
        int iconOnline = isDark ? 0xFF4ADE80 : 0xFF22C55E;
        int iconOffline = isDark ? 0xFF64748B : 0xFF94A3B8;
        for (int pass = 0; pass < 2; pass++) {
            for (int i = 0; i < history.length(); i++) {
                final JSONObject item = history.optJSONObject(i);
                if (item == null) continue;
                final boolean online = onlineCodes.contains(item.optString("code"));
                if ((pass == 0) != online) continue;
                LinearLayout card = new LinearLayout(this);
                card.setOrientation(LinearLayout.HORIZONTAL); card.setGravity(Gravity.CENTER_VERTICAL);
                card.setPadding(dp(14), dp(12), dp(12), dp(12));
                card.setBackground(bg(C_CARD, 14));
                LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(-1, -2);
                clp.setMargins(0, 0, 0, dp(10));
                card.setLayoutParams(clp);
                PcIconView icon = new PcIconView(this, online ? iconOnline : iconOffline);
                LinearLayout.LayoutParams ilp = lp(42, 34, 0); ilp.setMargins(0, 0, dp(8), 0);
                card.addView(icon, ilp);
                LinearLayout mid = new LinearLayout(this); mid.setOrientation(LinearLayout.VERTICAL);
                TextView name = new TextView(this);
                name.setText(item.optString("name", item.optString("code")));
                name.setTextColor(C_TEXT); name.setTextSize(14); name.setTypeface(Typeface.DEFAULT_BOLD);
                mid.addView(name);
                TextView sub = new TextView(this);
                sub.setText("设备码 " + item.optString("code"));
                sub.setTextColor(C_MUTED); sub.setTextSize(11);
                mid.addView(sub);
                card.addView(mid, lp(0, -2, 1));
                Button go = new Button(this);
                go.setText("进入桌面"); go.setAllCaps(false); go.setTextSize(12); go.setTextColor(Color.WHITE);
                go.setBackground(bg(C_ACCENT, 18));
                go.setOnClickListener(v -> connectItem(item));
                card.addView(go, lp(92, 38, 0));
                card.setOnClickListener(v -> showHistoryMenu(item));
                historyList.addView(card);
            }
        }
    }

    void manualRefresh(View icon) {
        if (icon != null) icon.animate().rotationBy(360f).setDuration(600).start();
        refreshHistory();
        refreshPresenceNow();
        if (accountLoggedIn()) {
            show("正在刷新连接历史…");
            syncAccountInBackground();
        } else {
            toast("已刷新");
        }
    }
    void detectDecoderCaps() {
        try {
            boolean hdrDisplay = false;
            try {
                android.view.Display d = getWindowManager().getDefaultDisplay();
                for (int t : d.getHdrCapabilities().getSupportedHdrTypes())
                    if (t == android.view.Display.HdrCapabilities.HDR_TYPE_HDR10) hdrDisplay = true;
            } catch (Throwable ignored) { }
            boolean hwAv1 = false, hwHevc = false, hwH264 = false, hdrAv1 = false, hdrHevc = false;
            android.media.MediaCodecList mcl = new android.media.MediaCodecList(android.media.MediaCodecList.ALL_CODECS);
            for (android.media.MediaCodecInfo ci : mcl.getCodecInfos()) {
                if (ci.isEncoder()) continue;
                boolean hw = true;
                if (android.os.Build.VERSION.SDK_INT >= 29) hw = ci.isHardwareAccelerated() && !ci.isSoftwareOnly();
                if (!hw) continue;
                for (String t : ci.getSupportedTypes()) {
                    if ("video/av01".equals(t)) { hwAv1 = true; if (hdrDisplay && supports10bitDecode(ci, t)) hdrAv1 = true; }
                    else if ("video/hevc".equals(t)) { hwHevc = true; if (hdrDisplay && supports10bitDecode(ci, t)) hdrHevc = true; }
                    else if ("video/avc".equals(t)) hwH264 = true;
                }
            }
            StringBuilder c = new StringBuilder(), h = new StringBuilder();
            if (hwAv1) c.append("av1,");
            if (hwHevc) c.append("hevc,");
            if (hwH264) c.append("h264,");
            if (c.length() == 0) c.append("h264"); else c.setLength(c.length() - 1);
            if (hdrAv1) h.append("av1,");
            if (hdrHevc) h.append("hevc,");
            if (h.length() > 0) h.setLength(h.length() - 1);
            clientCodecs = c.toString(); clientHdrCodecs = h.toString();
        } catch (Throwable ignored) { clientCodecs = "h264"; clientHdrCodecs = ""; }
        AppLog.i("yuankong", "decoder caps codecs=" + clientCodecs + " hdr=" + (clientHdrCodecs.isEmpty() ? "-" : clientHdrCodecs));
    }
    boolean supports10bitDecode(android.media.MediaCodecInfo ci, String type) {
        try {
            android.media.MediaCodecInfo.CodecCapabilities caps = ci.getCapabilitiesForType(type);
            for (android.media.MediaCodecInfo.CodecProfileLevel pl : caps.profileLevels) {
                if ("video/av01".equals(type)) {
                    if (pl.profile == android.media.MediaCodecInfo.CodecProfileLevel.AV1ProfileMain10 ||
                        pl.profile == android.media.MediaCodecInfo.CodecProfileLevel.AV1ProfileMain10HDR10) return true;
                } else if ("video/hevc".equals(type)) {
                    if (pl.profile == android.media.MediaCodecInfo.CodecProfileLevel.HEVCProfileMain10 ||
                        pl.profile == android.media.MediaCodecInfo.CodecProfileLevel.HEVCProfileMain10HDR10) return true;
                }
            }
        } catch (Throwable ignored) { }
        return false;
    }
    void startPresence() {
        if (presenceRunning) return;
        presenceRunning = true;
        ui.postDelayed(presenceTick, 300);
    }
    final Runnable presenceTick = new Runnable() {
        public void run() {
            if (!presenceRunning) return;
            if (connected) { ui.postDelayed(presenceTick, 4000); return; }
            final java.util.ArrayList<String> snapshot = new java.util.ArrayList<String>();
            for (int i = 0; i < history.length(); i++) {
                JSONObject o = history.optJSONObject(i);
                String c = o == null ? "" : o.optString("code");
                if (c.matches("[0-9]{9}") && !snapshot.contains(c)) snapshot.add(c);
            }
            if (snapshot.isEmpty()) { ui.postDelayed(presenceTick, 4000); return; }
            new Thread(() -> {
                final java.util.Set<String> found = java.util.Collections.synchronizedSet(new java.util.HashSet<String>());
                if (!isCellular()) found.addAll(probePresence(snapshot));
                java.util.ArrayList<Thread> workers = new java.util.ArrayList<Thread>();
                for (final String c : snapshot) {
                    if (found.contains(c)) continue;
                    localFound.remove(c);
                    Thread t = new Thread(() -> {
                        if (!presenceRunning || connected) return;
                        if (remoteReachable(c)) found.add(c);
                    }, "presence-" + c);
                    t.setDaemon(true); t.start(); workers.add(t);
                }
                for (Thread t : workers) { try { t.join(); } catch (InterruptedException ignored) { } }
                postPresence(found);
                if (presenceRunning) ui.postDelayed(presenceTick, 4000);
            }, "presence").start();
        }
    };
    void postPresence(final java.util.Set<String> found) {
        final java.util.ArrayList<String> snap;
        synchronized (found) { snap = new java.util.ArrayList<String>(found); }
        ui.post(() -> {
            if (!presenceRunning) return;
            boolean changed = snap.size() != onlineCodes.size();
            if (!changed) for (String c : snap) if (!onlineCodes.contains(c)) { changed = true; break; }
            if (changed) { onlineCodes.clear(); onlineCodes.addAll(snap); refreshHistory(); }
        });
    }
    boolean remoteReachable(String c) {
        try {
            JSONObject info=directory(c,false);
            String v4=info.optString("address"),v6=info.optString("address6");
            boolean ok=false;
            if(v6.matches("[23][0-9a-fA-F:]{4,38}")) ok=portReachable(v6,600);
            if(!ok && !isCellular() && v4.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")) ok=portReachable(v4,400);
            if(!ok) ok=relayReachable(c);
            return ok;
        } catch(Exception e) { return false; }
    }
    static boolean portReachable(String host,int timeoutMs) {
        try (java.net.Socket s=new java.net.Socket()) {
            s.connect(new java.net.InetSocketAddress(host,9460),timeoutMs);
            return true;
        } catch(Exception e) { return false; }
    }
    static boolean relayReachable(String code) {
        try {
            String slot=directory(code,true).getString("slot");
            if(!slot.matches("[0-9]{10}\\.[a-f0-9]{24}\\.[a-f0-9]{64}")) return false;
            if(srvRelayHost==null || srvRelayHost.isEmpty()) return false;
            try (java.net.Socket s=new java.net.Socket()) {
                s.connect(new java.net.InetSocketAddress(srvRelayHost,srvRelayPort),1200);
                s.setSoTimeout(1400);
                writeLine(s.getOutputStream(),"MDIAL "+code+" "+slot);
                return "OK".equals(readLine(s.getInputStream()));
            }
        } catch(Exception e) { return false; }
    }
    java.util.Set<String> probePresence(java.util.List<String> codes) {
        java.util.Set<String> result = new java.util.HashSet<String>();
        if (codes.isEmpty()) return result;
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            java.util.ArrayList<InetAddress> targets = new java.util.ArrayList<InetAddress>();
            try {
                java.util.Enumeration<NetworkInterface> nis = NetworkInterface.getNetworkInterfaces();
                while (nis != null && nis.hasMoreElements()) {
                    NetworkInterface ni = nis.nextElement();
                    if (!ni.isUp() || ni.isLoopback()) continue;
                    for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                        InetAddress b = ia.getBroadcast();
                        if (b instanceof Inet4Address && !targets.contains(b)) targets.add(b);
                    }
                }
            } catch (Exception ignored) { }
            InetAddress any = InetAddress.getByName("255.255.255.255");
            if (!targets.contains(any)) targets.add(any);
            java.util.Map<String, String> nonces = new java.util.HashMap<String, String>();
            SecureRandom rng = new SecureRandom();
            byte[] prefix = "RCLD2Q".getBytes(StandardCharsets.US_ASCII);
            for (String code : codes) {
                byte[] pkt = new byte[33];
                System.arraycopy(prefix, 0, pkt, 0, 6);
                System.arraycopy(code.getBytes(StandardCharsets.US_ASCII), 0, pkt, 6, 9);
                byte[] nonce = new byte[16]; rng.nextBytes(nonce);
                System.arraycopy(nonce, 0, pkt, 15, 16);
                nonces.put(hexBytes(nonce, 0, 16), code);
                for (InetAddress t : targets) {
                    try { sock.send(new DatagramPacket(pkt, pkt.length, t, 49873)); } catch (Exception ignored) { }
                }
            }
            long deadline = System.currentTimeMillis() + 500;
            byte[] buf = new byte[128];
            while (System.currentTimeMillis() < deadline) {
                try {
                    int wait = (int) Math.max(1, Math.min(150, deadline - System.currentTimeMillis()));
                    sock.setSoTimeout(wait);
                    DatagramPacket dp = new DatagramPacket(buf, buf.length);
                    sock.receive(dp);
                    if (dp.getLength() != 33) continue;
                    byte[] d = dp.getData();
                    if (!"RCLD2R".equals(new String(d, 0, 6, StandardCharsets.US_ASCII))) continue;
                    String code = new String(d, 6, 9, StandardCharsets.US_ASCII);
                    String want = nonces.get(hexBytes(d, 15, 16));
                    if (code.equals(want)) {result.add(code);localFound.put(code,dp.getAddress().getHostAddress());}
                } catch (java.net.SocketTimeoutException ste) { break; }
                catch (Exception ex) { break; }
            }
        } catch (Exception ignored) { }
        finally { if (sock != null) try { sock.close(); } catch (Exception ignored) { } }
        return result;
    }
    static String hexBytes(byte[] b, int off, int len) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < len; i++) sb.append(String.format("%02x", b[off + i]));
        return sb.toString();
    }

    TextView menuRow(String text, int color, Runnable click) {
        TextView r = new TextView(this); r.setText(text); r.setTextColor(color); r.setTextSize(14);
        r.setPadding(dp(4), dp(12), dp(4), dp(12)); r.setOnClickListener(v -> click.run());
        return r;
    }
    void menuSection(LinearLayout card, String text) {
        TextView t = new TextView(this); t.setText(text); t.setTextColor(C_MUTED); t.setTextSize(11);
        t.setPadding(dp(4), dp(8), 0, dp(2)); card.addView(t);
    }
    void menuLine(LinearLayout card) {
        View v = new View(this); v.setBackgroundColor(C_DIVIDER);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, Math.max(1, dp(1)));
        card.addView(v, lp);
    }
    void showHistoryMenu(final JSONObject item) {
        final FrameLayout ov = dialogOverlay();
        final LinearLayout card = dialogCard(ov);
        card.addView(dialogTitle(item.optString("name", item.optString("code", "设备")), ""));
        TextView sub = new TextView(this);
        sub.setText("设备码 " + item.optString("code")); sub.setTextColor(C_MUTED); sub.setTextSize(11);
        sub.setPadding(0, dp(2), 0, dp(8)); card.addView(sub);
        card.addView(menuRow("文件管理", C_TEXT, () -> { root.removeView(ov); openFileManager(item); }));
        card.addView(menuRow("更新被控端", C_TEXT, () -> { root.removeView(ov); checkUpdateItem(item); }));
        menuSection(card, "电源操作");
        card.addView(menuRow("远程唤醒", C_TEXT, () -> { root.removeView(ov); wakeDevice(item); }));
        card.addView(menuRow("锁定", C_TEXT, () -> { root.removeView(ov); confirmPower(item, "lock"); }));
        card.addView(menuRow("重启", C_TEXT, () -> { root.removeView(ov); confirmPower(item, "reboot"); }));
        card.addView(menuRow("关机", C_TEXT, () -> { root.removeView(ov); confirmPower(item, "shutdown"); }));
        menuLine(card);
        card.addView(menuRow("重命名…", C_TEXT, () -> { root.removeView(ov); showRenameDialog(item); }));
        card.addView(menuRow("清除保存的凭据", C_ERROR, () -> {
            root.removeView(ov);
            confirmAction("清除保存的凭据", "确定要清除这台设备保存的密码吗？", "清除", () -> clearCredentialsItem(item));
        }));
        card.addView(menuRow("删除记录", C_ERROR, () -> {
            root.removeView(ov);
            confirmAction("删除记录", "确定要删除这台设备的连接记录吗？" + (accountLoggedIn() ? "\n账号同步记录也会删除。" : ""), "删除", () -> deleteHistoryItem(item));
        }));
        card.addView(menuRow("取消", C_MUTED, () -> root.removeView(ov)));
    }
    void clearCredentialsItem(final JSONObject item) {
        try {
            item.put("pwd_enc", ""); item.put("updated_at", System.currentTimeMillis());
            saveHistory(); refreshHistory();
            if (prefs.contains("account_token")) syncAccountInBackground();
            toast("已清除保存的凭据");
        } catch (Exception ignored) { }
    }
    void confirmAction(String title, String message, String okLabel, final Runnable action) {
        final FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        card.addView(dialogTitle(title, ""));
        TextView msg = new TextView(this);
        msg.setText(message); msg.setTextColor(C_TEXT); msg.setTextSize(13);
        msg.setPadding(0, dp(8), 0, dp(12)); card.addView(msg);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        card.addView(row);
        TextView ok = dialogButton(okLabel, C_ERROR, Color.WHITE);
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(44), 1); lp1.setMargins(0, 0, dp(8), 0);
        ok.setLayoutParams(lp1);
        ok.setOnClickListener(v -> { root.removeView(ov); action.run(); });
        row.addView(ok);
        TextView cancel = dialogButton("取消", C_CHIP, C_DARK);
        cancel.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        cancel.setOnClickListener(v -> root.removeView(ov)); row.addView(cancel);
    }
    void deleteHistoryItem(final JSONObject item) {
        final String code = item.optString("code");
        for (int i = history.length() - 1; i >= 0; i--) {
            JSONObject o = history.optJSONObject(i);
            if (o != null && code.equals(o.optString("code"))) {
                try { o.put("pwd_enc", ""); } catch (Exception ignored) { }
                history.remove(i);
            }
        }
        saveHistory(); refreshHistory();
        if (accountLoggedIn()) {
            show("正在删除账号同步记录…");
            new Thread(() -> {
                try {
                    accountRequest("DELETE", "/history?device_code=" + code, null, prefs.getString("account_token", ""));
                    ui.post(() -> { show("已删除记录"); syncAccountInBackground(); });
                } catch (Exception e) {
                    final String m = accountErr(e.getMessage());
                    ui.post(() -> show("已从本机删除；账号记录删除失败：" + m));
                }
            }, "delete-history").start();
        } else {
            show("已删除记录");
        }
    }
    void showRenameDialog(final JSONObject item) {
        final FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        card.addView(dialogTitle("重命名", ""));
        card.addView(dialogLabel("设备名称"));
        final EditText name = dialogInput("设备名称", item.optString("name", ""), false, false);
        card.addView(name, new LinearLayout.LayoutParams(-1, -2));
        final TextView err = new TextView(this); err.setTextColor(C_ERROR); err.setTextSize(11);
        err.setMinHeight(dp(22)); card.addView(err);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, -2); rp.setMargins(0, dp(6), 0, 0);
        card.addView(row, rp);
        TextView ok = dialogButton("保存", C_ACCENT, Color.WHITE);
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(44), 1); lp1.setMargins(0, 0, dp(8), 0);
        ok.setLayoutParams(lp1);
        ok.setOnClickListener(v -> {
            String n = name.getText().toString().trim();
            if (n.isEmpty() || n.length() > 60) { err.setText("请输入设备名称"); return; }
            try { item.put("name", n); item.put("updated_at", System.currentTimeMillis()); saveHistory(); refreshHistory();
                if (prefs.contains("account_token")) syncAccountInBackground();
                root.removeView(ov);
            } catch (Exception ignored) { }
        });
        row.addView(ok);
        TextView cancel = dialogButton("取消", C_CHIP, C_DARK);
        cancel.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        cancel.setOnClickListener(v -> root.removeView(ov)); row.addView(cancel);
    }
    void confirmPower(final JSONObject item, final String action) {
        final FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        String label = action.equals("lock") ? "锁定" : (action.equals("reboot") ? "重启" : "关机");
        card.addView(dialogTitle("电源操作", ""));
        TextView msg = new TextView(this);
        msg.setText("确定要" + label + "被控端“" + item.optString("name", item.optString("code")) + "”吗？"
                + ((action.equals("reboot") || action.equals("shutdown")) ? "\n当前会话会断开。" : ""));
        msg.setTextColor(C_TEXT); msg.setTextSize(13); msg.setPadding(0, dp(8), 0, dp(12));
        card.addView(msg);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        card.addView(row);
        TextView ok = dialogButton("确定", C_ERROR, Color.WHITE);
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(44), 1); lp1.setMargins(0, 0, dp(8), 0);
        ok.setLayoutParams(lp1);
        ok.setOnClickListener(v -> { root.removeView(ov); powerAction(item, action); });
        row.addView(ok);
        TextView cancel = dialogButton("取消", C_CHIP, C_DARK);
        cancel.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        cancel.setOnClickListener(v -> root.removeView(ov)); row.addView(cancel);
    }
    void openFileManager(JSONObject item) {
        if (fileManager != null) { toast("文件管理已打开"); return; }
        try { fileManager = new MobileFiles.Screen(this, item); updatePipParams(); }
        catch (Exception e) { fileManager = null; toast("无法打开文件管理：" + e.getClass().getSimpleName()); }
    }

    void checkUpdateItem(final JSONObject item) {
        final String code = item.optString("code");
        String pwd = decryptLocal(item.optString("pwd_enc"));
        if (!pwd.matches("[0-9]{6}")) { toast("这台设备没有保存的密码，请先连接一次"); return; }
        final String password = pwd;
        final String label = item.optString("name", code);
        toast("正在检查被控端版本…");
        new Thread(() -> {
            try {
                JSONObject vr = remoteCheckWithPassword(code, password);
                if (!vr.optBoolean("ok")) throw new Exception(vr.optString("error", "unknown"));
                final String cur = vr.optString("current", ""), latest = vr.optString("latest", "");
                if (!vr.optBoolean("update_available", false)) {
                    ui.post(() -> toast("被控端已是最新版本" + (cur.isEmpty() ? "" : "（" + cur + "）")));
                    return;
                }
                ui.post(() -> showRemoteUpdateConfirm(label, cur, latest,
                        () -> triggerRemoteUpdateWithPassword(code, password, label)));
            } catch (Exception e) { final String msg = friendly(e); ui.post(() -> toast("检查被控端版本失败：" + msg)); }
        }, "check-update").start();
    }
    JSONObject remoteCheckWithPassword(String code, String password) throws Exception {
        SSLSocket s = null, v = null;
        try {
            String target = resolveHost(code);
            s = openTls(target, 9460); s.setSoTimeout(12000);
            writeLine(s.getOutputStream(), "LOGIN " + code + " " + password);
            JSONObject lr = new JSONObject(readLine(s.getInputStream()));
            if (!lr.optBoolean("ok")) throw new Exception("设备码或密码错误");
            String tk = lr.getString("token");
            v = openTls(target, 9460); v.setSoTimeout(12000);
            writeLine(v.getOutputStream(), "VERSION " + tk);
            return new JSONObject(readLine(v.getInputStream()));
        } finally { closeQuietly(v); closeQuietly(s); }
    }
    JSONObject remoteUpdateWithPassword(String code, String password) throws Exception {
        SSLSocket s = null, p = null;
        try {
            String target = resolveHost(code);
            s = openTls(target, 9460); s.setSoTimeout(12000);
            writeLine(s.getOutputStream(), "LOGIN " + code + " " + password);
            JSONObject lr = new JSONObject(readLine(s.getInputStream()));
            if (!lr.optBoolean("ok")) throw new Exception("设备码或密码错误");
            String tk = lr.getString("token");
            p = openTls(target, 9460); p.setSoTimeout(30000);
            writeLine(p.getOutputStream(), "UPDATE " + tk);
            return new JSONObject(readLine(p.getInputStream()));
        } finally { closeQuietly(p); closeQuietly(s); }
    }
    JSONObject hostUpdateRequest(String target, String sessionToken, String op, int timeoutMs) throws Exception {
        SSLSocket p = null;
        try {
            p = openTls(target, 9460); p.setSoTimeout(timeoutMs);
            writeLine(p.getOutputStream(), op + " " + sessionToken);
            return new JSONObject(readLine(p.getInputStream()));
        } finally { closeQuietly(p); }
    }
    void showRemoteUpdateConfirm(String label, String cur, String latest, Runnable onYes) {
        new AlertDialog.Builder(this).setTitle("更新被控端")
                .setMessage("被控端“" + label + "”版本不是最新（" + cur + "），最新版本为 " + latest + "。\n\n是否立即更新？\n更新完成后被控端服务会重启，当前连接会断开。")
                .setNegativeButton("取消", null)
                .setPositiveButton("立即更新", (d, w) -> onYes.run()).show();
    }
    void triggerRemoteUpdateWithPassword(final String code, final String password, final String label) {
        toast("正在更新被控端…");
        new Thread(() -> {
            try {
                JSONObject r = remoteUpdateWithPassword(code, password);
                final String msg = r.optBoolean("ok") ? ("已开始更新被控端“" + label + "”，服务重启后生效")
                        : ("更新被控端失败：" + r.optString("error", "unknown"));
                ui.post(() -> toast(msg));
            } catch (Exception e) { final String msg = friendly(e); ui.post(() -> toast("更新被控端失败：" + msg)); }
        }, "remote-update").start();
    }
    void checkHostUpdatePrompt(final String target, final String session) {
        new Thread(() -> {
            try {
                JSONObject vr = hostUpdateRequest(target, session, "VERSION", 12000);
                if (!vr.optBoolean("ok") || !vr.optBoolean("update_available", false)) return;
                final String cur = vr.optString("current", ""), latest = vr.optString("latest", "");
                ui.post(() -> {
                    if (!connected || token == null || !session.equals(token)) return;
                    showRemoteUpdateConfirm(deviceName, cur, latest, () -> {
                        toast("正在更新被控端…");
                        new Thread(() -> {
                            try {
                                JSONObject r = hostUpdateRequest(target, session, "UPDATE", 30000);
                                final String msg = r.optBoolean("ok") ? "已开始更新被控端，服务重启后生效"
                                        : ("更新被控端失败：" + r.optString("error", "unknown"));
                                ui.post(() -> toast(msg));
                            } catch (Exception e) { final String msg = friendly(e); ui.post(() -> toast("更新被控端失败：" + msg)); }
                        }, "remote-update").start();
                    });
                });
            } catch (Exception ignored) { }
        }, "update-check").start();
    }
    void powerAction(final JSONObject item, final String action) {
        final String code = item.optString("code");
        String pwd = decryptLocal(item.optString("pwd_enc"));
        if (!pwd.matches("[0-9]{6}")) { toast("这台设备没有保存的密码，请先连接一次"); return; }
        final String password = pwd; final String label = action.equals("lock") ? "锁定" : (action.equals("reboot") ? "重启" : "关机");
        new Thread(() -> {
            SSLSocket s = null, p = null;
            try {
                String host = resolveHost(code);
                s = openTls(host, 9460);
                writeLine(s.getOutputStream(), "LOGIN " + code + " " + password);
                JSONObject lr = new JSONObject(readLine(s.getInputStream()));
                if (!lr.optBoolean("ok")) throw new Exception("设备码或密码错误");
                String tk = lr.getString("token");
                p = openTls(host, 9460);
                writeLine(p.getOutputStream(), "POWER " + tk + " " + action);
                JSONObject pr = new JSONObject(readLine(p.getInputStream()));
                if (pr.optBoolean("ok")) toast("已向被控端发送" + label + "指令");
                else toast("发送" + label + "指令失败：" + pr.optString("error", "unknown"));
            } catch (Exception e) { toast("发送" + label + "指令失败：" + friendly(e)); }
            finally { closeQuietly(s); closeQuietly(p); }
        }, "power").start();
    }

    void connectItem(JSONObject item) {
        hostEdit.setText(item.optString("host", prefs.getString("last_host", "")));
        portEdit.setText(item.optString("port", prefs.getString("last_port", "9460")));
        codeEdit.setText(item.optString("code"));
        String pwd = decryptLocal(item.optString("pwd_enc"));
        pwdEdit.setText(pwd);
        if (item.optBoolean("request", false) && !pwd.matches("[0-9]{6}")) { doRequestConnect(item.optString("code")); return; }
        if (pwd.matches("[0-9]{6}")) doConnect(); else showConnectDialog();
    }

    void updateAudioToggle() {
        if (audioToggle != null) audioToggle.setText(audioOn ? "电脑声音：开" : "电脑声音：关");
    }

    void stopAudio() {
        MobileAudio.Session s = audioSession;
        audioSession = null; audioOn = false;
        if (s != null) s.stop();
        updateAudioToggle();
    }

    void toggleAudio(boolean on) {
        if (!on) { stopAudio(); return; }
        if (!connected || token == null || activeHost == null) { toast("连接桌面后才能开启电脑声音"); return; }
        if (audioSession != null) return;
        final MobileAudio.Session[] box = new MobileAudio.Session[1];
        final String target = activeHost, session = token;
        MobileAudio.Session s = new MobileAudio.Session(this, target, 9460, session,
                (t, p) -> openTls(t, p), reason -> ui.post(() -> {
                    if (audioSession == box[0]) { stopAudio(); toast(reason); }
                }));
        box[0] = s; audioSession = s; audioOn = true; updateAudioToggle();
        s.start();
        toast("电脑声音已开启");
    }

    void updateClipboardToggle() {
        if (clipToggle != null) clipToggle.setText(clipboardOn ? "剪贴板同步：开" : "剪贴板同步：关");
    }

    void updatePrivacyToggle() {
        if (privacyToggle != null) privacyToggle.setText(privacyOn ? "隐私模式：开" : "隐私模式：关");
    }

    void updateLockOnToggle() {
        if (lockOnToggle != null) lockOnToggle.setText(lockOn ? "断开时锁屏：开" : "断开时锁屏：关");
    }

    void stopPrivacy() {
        PrivacyLink l = privacyLink;
        privacyLink = null; privacyOn = false;
        if (l != null) l.stop();
        updatePrivacyToggle();
    }

    void togglePrivacy(boolean on) {
        if (!on) { stopPrivacy(); return; }
        if (!connected || token == null || activeHost == null) {
            toast("连接桌面后才能开启隐私模式"); return;
        }
        if (privacyLink != null) return;
        final PrivacyLink[] box = new PrivacyLink[1];
        final String target = activeHost, session = token;
        PrivacyLink l = new PrivacyLink(this, target, 9460, session,
                (t, p) -> openTls(t, p), reason -> ui.post(() -> {
                    if (privacyLink == box[0]) { stopPrivacy(); toast(reason); }
                }));
        box[0] = l; privacyLink = l; privacyOn = true; updatePrivacyToggle();
        l.start();
        toast("隐私模式已开启");
    }

    void toggleLockOn(final boolean on) {
        if (!connected || token == null || activeHost == null) {
            toast("连接桌面后才能设置"); return;
        }
        final String target = activeHost, session = token;
        lockOn = on; updateLockOnToggle();
        new Thread(() -> {
            try {
                PrivacyLink.setLockOn((t, p) -> openTls(t, p), target, 9460, session, on);
                ui.post(() -> toast(on ? "断开时将锁定电脑" : "已关闭断开锁屏"));
            } catch (Exception e) {
                ui.post(() -> { lockOn = !on; updateLockOnToggle(); toast("设置失败"); });
            }
        }, "lockon").start();
    }

    void stopClipboard() {
        MobileClipboard.Session s = clipboard;
        clipboard = null; clipboardOn = false;
        if (s != null) s.stop();
        updateClipboardToggle();
    }

    void toggleClipboard(boolean on) {
        if (!on) { stopClipboard(); return; }
        if (!connected || token == null || activeHost == null) {
            toast("连接桌面后才能开启剪贴板同步"); return;
        }
        if (clipboard != null) return;
        final MobileClipboard.Session[] box = new MobileClipboard.Session[1];
        final String target = activeHost, session = token;
        MobileClipboard.Session s = new MobileClipboard.Session(this, target, 9460, session,
                (t, p) -> openTls(t, p), new MobileClipboard.Listener() {
                    @Override public void onStopped(String reason) {
                        ui.post(() -> {
                            if (clipboard == box[0]) { stopClipboard(); toast(reason); }
                        });
                    }
                    @Override public void onToast(String message) { toast(message); }
                });
        box[0] = s; clipboard = s; clipboardOn = true; updateClipboardToggle();
        s.start();
        toast("剪贴板同步已开启");
    }

    LinearLayout buildControls() {
        LinearLayout holder = new LinearLayout(this);
        holder.setOrientation(LinearLayout.VERTICAL); holder.setGravity(Gravity.END);
        triggerBtn = new Button(this);
        triggerBtn.setText("≡"); triggerBtn.setTextSize(20); triggerBtn.setTextColor(Color.WHITE);
        triggerBtn.setBackground(bg(C_TRIGGER_BG, 24));
        holder.addView(triggerBtn, lp(48, 48, 0));
        controlBody = new LinearLayout(this);
        controlBody.setOrientation(LinearLayout.VERTICAL); controlBody.setPadding(dp(10), dp(18), dp(10), dp(12));
        controlPanel = new ScrollView(this);
        controlPanel.setFillViewport(true);
        controlPanel.setBackground(bg(C_PANEL_BG, 0));
        controlPanel.setVerticalScrollBarEnabled(true);
        controlPanel.setScrollbarFadingEnabled(false);
        controlPanel.setVisibility(View.GONE);
        controlPanel.addView(controlBody, new ScrollView.LayoutParams(-1, -2));
        TextView menuTitle = new TextView(this);
        menuTitle.setText("控制中心"); menuTitle.setTextColor(C_DARK); menuTitle.setTextSize(14);
        menuTitle.setTypeface(Typeface.DEFAULT_BOLD); menuTitle.setPadding(dp(4), 0, 0, dp(10));
        controlBody.addView(menuTitle, new LinearLayout.LayoutParams(-1, -2));
        mouseToggle = new TextView(this);
        mouseToggle.setText("模式：直接触控"); mouseToggle.setTextColor(C_DARK); mouseToggle.setTextSize(12);
        mouseToggle.setGravity(Gravity.CENTER_VERTICAL); mouseToggle.setPadding(dp(10), dp(6), dp(6), dp(6));
        mouseToggle.setBackground(bg(C_PANEL_SOFT, 10));
        mouseToggle.setOnClickListener(v -> {
            pointerMode = !pointerMode; touch.pointerMode = pointerMode; touch.invalidate();
            mouseToggle.setText(pointerMode ? "模式：触控板" : "模式：直接触控");
        });
        qualityButton = ctrlButton("画质  ›", () -> {});
        qualityButton.setOnClickListener(v -> { qualityNavigate(1); requestQuality("get"); });
        controlBody.addView(qualityButton);
        LinearLayout.LayoutParams mp = lp(-1, 38, 0); mp.topMargin = dp(3);
        controlBody.addView(mouseToggle, mp);
        controlBody.addView(ctrlButton("手机键盘", () -> showPhoneKeyboard()));
        controlBody.addView(ctrlButton("电脑键盘", () -> showPcKeyboard()));
        controlBody.addView(ctrlButton("显示桌面", () -> runCombo(91, 68)));
        displaySection = new LinearLayout(this); displaySection.setOrientation(LinearLayout.VERTICAL);
        controlBody.addView(displaySection, new LinearLayout.LayoutParams(-1, -2));
        updateDisplaySection();
        final TextView netToggle = new TextView(this);
        netToggle.setText(showNetBar ? "网络状态：显示" : "网络状态：隐藏");
        netToggle.setTextColor(C_TEXT); netToggle.setTextSize(12); netToggle.setGravity(Gravity.CENTER_VERTICAL);
        netToggle.setPadding(dp(10), 0, dp(6), 0); netToggle.setBackground(bg(C_MENU_BG, 9));
        netToggle.setOnClickListener(v -> {
            showNetBar = !showNetBar;
            prefs.edit().putBoolean("show_netbar", showNetBar).apply();
            netToggle.setText(showNetBar ? "网络状态：显示" : "网络状态：隐藏");
            if (netBar != null) netBar.setVisibility(showNetBar && connected ? View.VISIBLE : View.GONE);
        });
        LinearLayout.LayoutParams ntp = lp(-1, 39, 0); ntp.setMargins(0, dp(3), 0, 0);
        controlBody.addView(netToggle, ntp);
        clipToggle = new TextView(this);
        clipToggle.setTextColor(C_TEXT); clipToggle.setTextSize(12); clipToggle.setGravity(Gravity.CENTER_VERTICAL);
        clipToggle.setPadding(dp(10), 0, dp(6), 0); clipToggle.setBackground(bg(C_MENU_BG, 9));
        clipToggle.setOnClickListener(v -> toggleClipboard(!clipboardOn));
        controlBody.addView(clipToggle, ntp);
        updateClipboardToggle();
        audioToggle = new TextView(this);
        audioToggle.setTextColor(C_TEXT); audioToggle.setTextSize(12); audioToggle.setGravity(Gravity.CENTER_VERTICAL);
        audioToggle.setPadding(dp(10), 0, dp(6), 0); audioToggle.setBackground(bg(C_MENU_BG, 9));
        audioToggle.setOnClickListener(v -> toggleAudio(!audioOn));
        LinearLayout.LayoutParams atp = lp(-1, 39, 0); atp.setMargins(0, dp(3), 0, 0);
        controlBody.addView(audioToggle, atp);
        updateAudioToggle();
        controlBody.addView(ctrlButton("小窗模式", () -> enterRemotePip()));
        controlBody.addView(ctrlButton("文件管理", () -> {
            JSONObject entry = activeCode == null ? null : findHistory(activeCode);
            if (entry == null) {
                entry = new JSONObject();
                try { entry.put("code", activeCode == null ? "" : activeCode); entry.put("name", deviceName); } catch (Exception ignored) {}
            }
            openFileManager(entry);
        }));
        privacyToggle = new TextView(this);
        privacyToggle.setTextColor(C_TEXT); privacyToggle.setTextSize(12); privacyToggle.setGravity(Gravity.CENTER_VERTICAL);
        privacyToggle.setPadding(dp(10), 0, dp(6), 0); privacyToggle.setBackground(bg(C_MENU_BG, 9));
        privacyToggle.setOnClickListener(v -> togglePrivacy(!privacyOn));
        LinearLayout.LayoutParams ptp = lp(-1, 39, 0); ptp.setMargins(0, dp(3), 0, 0);
        controlBody.addView(privacyToggle, ptp);
        updatePrivacyToggle();
        lockOnToggle = new TextView(this);
        lockOnToggle.setTextColor(C_TEXT); lockOnToggle.setTextSize(12); lockOnToggle.setGravity(Gravity.CENTER_VERTICAL);
        lockOnToggle.setPadding(dp(10), 0, dp(6), 0); lockOnToggle.setBackground(bg(C_MENU_BG, 9));
        lockOnToggle.setOnClickListener(v -> toggleLockOn(!lockOn));
        LinearLayout.LayoutParams ltp = lp(-1, 39, 0); ltp.setMargins(0, dp(3), 0, 0);
        controlBody.addView(lockOnToggle, ltp);
        updateLockOnToggle();
        controlBody.addView(ctrlButton("断开", () -> disconnect("已断开")));
        return holder;
    }
    Button ctrlButton(String text, Runnable click) {
        Button b = new Button(this);
        b.setText(text); b.setAllCaps(false); b.setTextSize(12); b.setTextColor(C_TEXT); b.setGravity(Gravity.CENTER_VERTICAL);
        b.setPadding(dp(10), 0, dp(6), 0);
        b.setBackground(bg(C_MENU_BG, 9));
        b.setOnClickListener(v -> { hideSidePanel(); click.run(); });
        LinearLayout.LayoutParams p = lp(-1, 39, 0); p.setMargins(0, dp(3), 0, 0);
        b.setLayoutParams(p);
        return b;
    }

    TextView pcBaseKey(String label) {
        TextView k = new TextView(this);
        k.setText(label); k.setTextColor(C_DARK); k.setTextSize(10);
        k.setGravity(Gravity.CENTER); k.setBackground(bg(C_KEY_BG, 6));
        k.setSingleLine(true);
        return k;
    }
    void addPcKey(LinearLayout row, String label, final int vk, float weight) {
        TextView k = pcBaseKey(label);
        k.setOnClickListener(v -> pcPressKey(vk));
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(30), weight);
        p.setMargins(1, 1, 1, 1);
        row.addView(k, p);
    }
    void addPcMod(LinearLayout row, String label, final int which, float weight) {
        TextView k = pcBaseKey(label);
        k.setTag(which);
        pcModList.add(k);
        k.setOnClickListener(v -> {
            if (!pcLockOn) { pcTapSingle(pcModVk(which)); return; }
            if (which == 0) pcShiftLock = !pcShiftLock;
            else if (which == 1) pcCtrlLock = !pcCtrlLock;
            else if (which == 2) pcAltLock = !pcAltLock;
            else pcWinLock = !pcWinLock;
            updatePcMods();
        });
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(30), weight);
        p.setMargins(1, 1, 1, 1);
        row.addView(k, p);
    }
    void pcTapSingle(final int vk) {
        new Thread(() -> {
            sendInput("k " + vk + " d");
            try { Thread.sleep(25); } catch (Exception ignored) {}
            sendInput("k " + vk + " u");
        }).start();
    }
    void updatePcLockBtn() {
        if (pcLockBtn == null) return;
        pcLockBtn.setBackground(bg(pcLockOn ? C_ACCENT : C_CHIP, 6));
        pcLockBtn.setTextColor(pcLockOn ? Color.WHITE : C_DARK);
        pcLockBtn.setText(pcLockOn ? "锁定中" : "锁定");
    }
    boolean pcModLocked(int which) {
        return which == 0 ? pcShiftLock : (which == 1 ? pcCtrlLock : (which == 2 ? pcAltLock : pcWinLock));
    }
    int pcModVk(int which) { return which == 0 ? 16 : (which == 1 ? 17 : (which == 2 ? 18 : 91)); }
    String pcModName(int which) { return which == 0 ? "Shift" : (which == 1 ? "Ctrl" : (which == 2 ? "Alt" : "Win")); }
    void pcToggleLock(int which) {
        boolean now = !pcModLocked(which);
        if (which == 0) { pcShiftLock = now; pcShift = false; }
        else if (which == 1) { pcCtrlLock = now; pcCtrl = false; }
        else if (which == 2) { pcAltLock = now; pcAlt = false; }
        else { pcWinLock = now; pcWin = false; }
        updatePcMods();
    }
    void clearPcMods() {
        pcShift = pcCtrl = pcAlt = pcWin = false;
        pcShiftLock = pcCtrlLock = pcAltLock = pcWinLock = false;
        updatePcMods();
    }
    void updatePcMods() {
        for (TextView v : pcModList) {
            int which = (Integer) v.getTag();
            boolean locked = pcModLocked(which);
            boolean on = which == 0 ? pcShift : (which == 1 ? pcCtrl : (which == 2 ? pcAlt : pcWin));
            v.setBackground(bg(locked ? C_LOCK_BG : (on ? C_ACCENT : C_KEY_BG), 6));
            v.setTextColor(on || locked ? Color.WHITE : C_DARK);
        }
        updatePcLockBtn();
        if (pcHint != null) {
            if (!pcLockOn) {
                pcHint.setText("锁定已关闭：Ctrl/Alt/Shift/Win 按一下只发送单键");
                pcHint.setTextColor(C_MUTED);
            } else {
                StringBuilder locked = new StringBuilder();
                if (pcCtrlLock) locked.append("Ctrl ");
                if (pcAltLock) locked.append("Alt ");
                if (pcShiftLock) locked.append("Shift ");
                if (pcWinLock) locked.append("Win ");
                if (locked.length() > 0) {
                    pcHint.setText("已选：" + locked.toString().trim() + "（之后点击/按键都带它；再点修饰键取消）");
                    pcHint.setTextColor(C_ACCENT);
                } else {
                    pcHint.setText("锁定已开启：点 Ctrl/Alt/Shift/Win 选中，再点目标键或屏幕=组合");
                    pcHint.setTextColor(C_ACCENT);
                }
            }
        }
    }
    void pcCombo(final int... vks) {
        new Thread(() -> {
            java.util.ArrayList<Integer> seq = new java.util.ArrayList<Integer>();
            if (pcCtrlLock) seq.add(17);
            if (pcAltLock) seq.add(18);
            if (pcShiftLock) seq.add(16);
            if (pcWinLock) seq.add(91);
            for (int vk : vks) if (!seq.contains(vk)) seq.add(vk);
            for (Integer vk : seq) sendInput("k " + vk + " d");
            try { Thread.sleep(35); } catch (Exception ignored) {}
            for (int i = seq.size() - 1; i >= 0; i--) sendInput("k " + seq.get(i) + " u");
        }).start();
    }
    void pcPressKey(final int vk) {
        final boolean sh = pcShift || pcShiftLock, ct = pcCtrl || pcCtrlLock, al = pcAlt || pcAltLock, wi = pcWin || pcWinLock;
        new Thread(() -> {
            if (ct) sendInput("k 17 d");
            if (al) sendInput("k 18 d");
            if (sh) sendInput("k 16 d");
            if (wi) sendInput("k 91 d");
            sendInput("k " + vk + " d");
            try { Thread.sleep(25); } catch (Exception ignored) {}
            sendInput("k " + vk + " u");
            if (wi) sendInput("k 91 u");
            if (sh) sendInput("k 16 u");
            if (al) sendInput("k 18 u");
            if (ct) sendInput("k 17 u");
            pcShift = pcCtrl = pcAlt = pcWin = false;
            ui.post(this::updatePcMods);
        }).start();
    }
    LinearLayout pcRow() {
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        return row;
    }
    LinearLayout buildPcKeyboard() {
        LinearLayout kb = new LinearLayout(this); kb.setOrientation(LinearLayout.VERTICAL);
        kb.setBackground(bg(C_KB_BG, 0)); kb.setPadding(dp(3), dp(4), dp(3), dp(6));
        pcHint = new TextView(this); pcHint.setTextSize(9); pcHint.setTextColor(C_MUTED);
        pcHint.setSingleLine(true); pcHint.setPadding(dp(4), dp(1), dp(4), dp(3));
        kb.addView(pcHint);
        LinearLayout topRow = new LinearLayout(this); topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);
        pcLockBtn = new TextView(this); pcLockBtn.setText("锁定"); pcLockBtn.setTextSize(10);
        pcLockBtn.setGravity(Gravity.CENTER); pcLockBtn.setSingleLine(true);
        pcLockBtn.setBackground(bg(C_CHIP, 6));
        pcLockBtn.setOnClickListener(v -> {
            pcLockOn = !pcLockOn;
            if (!pcLockOn) clearPcMods();
            updatePcMods();
        });
        LinearLayout.LayoutParams lockLp = new LinearLayout.LayoutParams(dp(44), dp(26));
        lockLp.setMargins(1, 1, dp(4), 1);
        topRow.addView(pcLockBtn, lockLp);
        HorizontalScrollView sh = new HorizontalScrollView(this);
        sh.setHorizontalScrollBarEnabled(false);
        LinearLayout.LayoutParams shLp = new LinearLayout.LayoutParams(0, -2, 1f);
        topRow.addView(sh, shLp);
        LinearLayout srow = new LinearLayout(this); srow.setOrientation(LinearLayout.HORIZONTAL);
        Object[][] combos = {{"Ctrl+C", new int[]{17,67}}, {"Ctrl+V", new int[]{17,86}}, {"Ctrl+X", new int[]{17,88}},
                {"Ctrl+Z", new int[]{17,90}}, {"Ctrl+A", new int[]{17,65}}, {"Ctrl+S", new int[]{17,83}},
                {"Ctrl+F", new int[]{17,70}}, {"Ctrl+W", new int[]{17,87}}, {"Ctrl+Shift+Esc", new int[]{17,16,27}},
                {"Alt+Tab", new int[]{18,9}}, {"Alt+F4", new int[]{18,115}}, {"Shift+Tab", new int[]{16,9}},
                {"Win+D", new int[]{91,68}}, {"Win+R", new int[]{91,82}}, {"Win+E", new int[]{91,69}}, {"Win+L", new int[]{91,76}}};
        for (Object[] x : combos) {
            TextView k = pcBaseKey((String) x[0]); k.setTextSize(9); k.setTextColor(C_ACCENT);
            k.setBackground(bg(C_KEY_ACCENT_BG, 6));
            final int[] keys = (int[]) x[1];
            k.setPadding(dp(8), 0, dp(8), 0);
            k.setOnClickListener(v -> pcCombo(keys));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-2, dp(26));
            p.setMargins(1, 1, 1, 1);
            srow.addView(k, p);
        }
        sh.addView(srow); kb.addView(topRow);
        HorizontalScrollView hs = new HorizontalScrollView(this);
        hs.setHorizontalScrollBarEnabled(false);
        LinearLayout special = new LinearLayout(this); special.setOrientation(LinearLayout.HORIZONTAL);
        Object[][] sp = {{"Esc",27},{"F1",112},{"F2",113},{"F3",114},{"F4",115},{"F5",116},{"F6",117},{"F7",118},
                {"F8",119},{"F9",120},{"F10",121},{"F11",122},{"F12",123},{"Prt",44},{"Ins",45},{"Del",46},
                {"Home",36},{"End",35},{"PgUp",33},{"PgDn",34},{"Pause",19},{"NumLk",144},
                {"N0",96},{"N1",97},{"N2",98},{"N3",99},{"N4",100},{"N5",101},{"N6",102},{"N7",103},{"N8",104},{"N9",105},
                {"N/",111},{"N*",106},{"N-",109},{"N+",107},{"N.",110},{"N↵",13}};
        for (Object[] x : sp) {
            TextView k = pcBaseKey((String) x[0]); k.setTextSize(9);
            final int vk = (Integer) x[1];
            k.setOnClickListener(v -> pcPressKey(vk));
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(dp(42), dp(26));
            p.setMargins(1, 1, 1, 1);
            special.addView(k, p);
        }
        hs.addView(special);
        kb.addView(hs);
        LinearLayout r1 = pcRow();
        Object[][] d1 = {{"1",49},{"2",50},{"3",51},{"4",52},{"5",53},{"6",54},{"7",55},{"8",56},{"9",57},{"0",48},
                {"-",189},{"=",187},{"⌫",8}};
        for (Object[] x : d1) addPcKey(r1, (String) x[0], (Integer) x[1], 1f);
        kb.addView(r1);
        LinearLayout r2 = pcRow();
        addPcKey(r2, "Tab", 9, 1.2f);
        Object[][] q = {{"Q",81},{"W",87},{"E",69},{"R",82},{"T",84},{"Y",89},{"U",85},{"I",73},{"O",79},{"P",80},
                {"[",219},{"]",221},{"\\",220}};
        for (Object[] x : q) addPcKey(r2, (String) x[0], (Integer) x[1], 1f);
        kb.addView(r2);
        LinearLayout r3 = pcRow();
        addPcKey(r3, "Caps", 20, 1.3f);
        Object[][] a = {{"A",65},{"S",83},{"D",68},{"F",70},{"G",71},{"H",72},{"J",74},{"K",75},{"L",76},
                {";",186},{"'",222}};
        for (Object[] x : a) addPcKey(r3, (String) x[0], (Integer) x[1], 1f);
        addPcKey(r3, "Enter", 13, 1.5f);
        kb.addView(r3);
        LinearLayout r4 = pcRow();
        addPcMod(r4, "Shift", 0, 1.5f);
        Object[][] z = {{"Z",90},{"X",88},{"C",67},{"V",86},{"B",66},{"N",78},{"M",77},
                {",",188},{".",190},{"/",191}};
        for (Object[] x : z) addPcKey(r4, (String) x[0], (Integer) x[1], 1f);
        addPcMod(r4, "Shift", 0, 1.5f);
        addPcKey(r4, "↑", 38, 1f);
        kb.addView(r4);
        LinearLayout r5 = pcRow();
        addPcMod(r5, "Ctrl", 1, 1.2f);
        addPcMod(r5, "Win", 3, 1.1f);
        addPcMod(r5, "Alt", 2, 1f);
        addPcKey(r5, "空格", 32, 3.6f);
        addPcMod(r5, "Alt", 2, 1f);
        addPcMod(r5, "Ctrl", 1, 1.2f);
        addPcKey(r5, "←", 37, 1f);
        addPcKey(r5, "↓", 40, 1f);
        addPcKey(r5, "→", 39, 1f);
        kb.addView(r5);
        updatePcMods();
        return kb;
    }

    LinearLayout buildBottomBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.VERTICAL);
        bar.setBackground(bg(C_BAR_BG, 0)); bar.setPadding(dp(8), dp(5), dp(8), dp(6));
        keyScroll = new HorizontalScrollView(this);
        keyScroll.setHorizontalScrollBarEnabled(false);
        keyRow = new LinearLayout(this); keyRow.setOrientation(LinearLayout.HORIZONTAL);
        keyRow.setPadding(0, 0, 0, 0);
        Object[][] defs = {{"Esc",27},{"Tab",9},{"Ctrl",17},{"Alt",18},{"Win",91},{"Enter",13},{"⌫",8},{"←",37},{"↑",38},{"↓",40},{"→",39}};
        for (Object[] d : defs) {
            final int vk = (Integer) d[1];
            TextView k = new TextView(this);
            k.setText((String) d[0]); k.setTextColor(C_DARK); k.setTextSize(11);
            k.setGravity(Gravity.CENTER); k.setBackground(bg(C_CHIP, 10));
            k.setOnClickListener(v -> pressKey(vk));
            LinearLayout.LayoutParams kp = new LinearLayout.LayoutParams(dp(48), dp(30));
            kp.setMargins(0, 0, dp(6), 0);
            keyRow.addView(k, kp);
        }
        keyScroll.addView(keyRow); keyScroll.setVisibility(View.GONE);
        bar.addView(keyScroll);
        keyBar = new LinearLayout(this); keyBar.setOrientation(LinearLayout.HORIZONTAL);
        keyBar.setGravity(Gravity.CENTER_VERTICAL); keyBar.setPadding(0, dp(4), 0, 0);
        keyEdit = new EditText(this); keyEdit.setHint("输入文字，支持中文"); keyEdit.setSingleLine(true);
        keyEdit.setTextSize(12); keyEdit.setTextColor(C_TEXT); keyEdit.setHintTextColor(C_INPUT_HINT);
        keyEdit.setBackground(bg(C_INPUT_BG, 12)); keyEdit.setPadding(dp(10), dp(6), dp(10), dp(6));
        keyBar.addView(keyEdit, lp(0, 34, 1));
        TextView send = new TextView(this); send.setText("发送"); send.setTextColor(Color.WHITE);
        send.setTextSize(12); send.setGravity(Gravity.CENTER); send.setBackground(bg(C_ACCENT, 12));
        send.setOnClickListener(v -> sendCommittedText());
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(dp(56), dp(34));
        sp.setMargins(dp(6), 0, 0, 0);
        keyBar.addView(send, sp);
        keyBar.setVisibility(View.GONE);
        bar.addView(keyBar);
        return bar;
    }

    // Sample over consecutive 500 ms windows. No drops on still desktops or a slow source.
    static final class FpsControl {
        long next;
        int bad, good;
        double floor;
        void reset() { next=0; bad=good=0; floor=0; }
        int sample(long now, int target, double actual, double kbps, double rtt, double queue, int rate, int base) {
            if (rtt>0 && (floor==0 || rtt<floor)) floor=rtt;
            if (now < next || target<=0 || rate<=0 || actual<5 || kbps<300) {bad=good=0; return 0;}
            boolean congested=queue>=30 || (floor>0 && rtt>floor+30 && rtt>1.6*floor);
            boolean behind=actual<target*0.91;
            bad=congested && (behind || queue>60) ? bad+1 : 0;
            good=!congested && actual>=target*0.94 ? good+1 : 0;
            int want=rate;
            if (bad>=3) {
                int sustainable=(int)Math.min(rate*0.76, Math.max(kbps*0.88,rate*0.50));
                want=Math.max(1000,sustainable/500*500);
            } else if (good>=14 && rate<base) want=Math.min(base,rate+Math.max(500,rate/5));
            if (want==rate) return 0;
            bad=good=0; next=now+(want<rate?5000:9000);
            return want;
        }
    }
    final FpsControl fpsControl=new FpsControl();
    boolean isCellular() {
        try {
            android.net.ConnectivityManager cm = (android.net.ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
            if (cm == null) return false;
            android.net.Network n = cm.getActiveNetwork();
            if (n == null) return false;
            android.net.NetworkCapabilities c = cm.getNetworkCapabilities(n);
            return c != null && c.hasTransport(android.net.NetworkCapabilities.TRANSPORT_CELLULAR)
                    && !c.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI);
        } catch (Exception e) { return false; }
    }

    void adaptStream(double fps,double mbps,long queue) {
        if (!connected || qualityBusy || switchingStream || qualityInfo==null || !"auto".equals(qualityInfo.optString("kind"))) return;
        int next=fpsControl.sample(android.os.SystemClock.elapsedRealtime(),qualityInfo.optInt("fps"),fps,mbps*1000,
                rttMs,queue,qualityInfo.optInt("rate"),qualityInfo.optInt("base"));
        if(next>0) requestQuality("adapt "+next);
    }
    String bitrateLabel(int k) { return k%1000==0 ? String.valueOf(k/1000) : String.format(java.util.Locale.US,"%.1f",k/1000.0); }
    TextView qualityButton;
    LinearLayout qualityBody;
    JSONObject qualityInfo;
    int qualityPage, qualitySeq;
    boolean qualityBusy;
    static final String[] Q_KIND = {"auto", "original", "ultra", "hd", "low", "custom"};
    static final String[] Q_NAMES = {"自动", "原画", "超清", "高清", "省流", "自定义"};
    static final int[] Q_RATES = {0, 30, 14, 8, 2, 0};

    void qualityNavigate(int page) {
        qualityPage = page;
        if (page == 0) {
            if (controlPanel.getChildAt(0) != controlBody) {
                controlPanel.removeAllViews();
                controlPanel.addView(controlBody, new ScrollView.LayoutParams(-1, -2));
            }
        } else {
            renderQuality();
        }
        controlPanel.scrollTo(0, 0);
    }
    void resetQuality() {
        fpsControl.reset(); qualitySeq++; qualityBusy = false; qualityInfo = null;
        qualityButton.setText("画质  ›");
        qualityNavigate(0);
    }
    void requestQuality(String action) {
        if (recovery.pending() || qualityBusy || !connected || token == null) return;
        if (currentDisplayOutput < 0) { loadDisplays(); return; }
        final int seq = ++qualitySeq, out = currentDisplayOutput, port = activePort;
        final String host = activeHost, tk = token;
        final boolean fitting = action.startsWith("phone ") || action.equals("host");
        final boolean displayChange = fitting || action.startsWith("mode ") || action.startsWith("scale ");
        final boolean adapting = action.startsWith("adapt ");
        if (displayChange && switchingStream) return;
        if (!adapting && !action.equals("get")) fpsControl.reset();
        qualityBusy = true;
        if (displayChange) switchingStream = true;
        renderQuality();
        new Thread(() -> {
            JSONObject result = null;
            try (SSLSocket sock = openTls(host, port)) {
                sock.setSoTimeout(fitting?45000:25000);
                writeLine(sock.getOutputStream(), "QUALITY " + tk + " " + out + " " + action);
                result = new JSONObject(readLine(sock.getInputStream()));
            } catch (Exception ex) { AppLog.w("yuankong", "quality: " + ex.getClass().getSimpleName()); }
            final JSONObject r = result;
            ui.post(() -> {
                if (seq != qualitySeq || !connected || !tk.equals(token)) return;
                qualityBusy = false;
                if (r != null && r.optBoolean("ok") && (fitting || r.optInt("output", -1) == out) && out == currentDisplayOutput) {
                    boolean autoKind = "auto".equals(r.optString("kind"));
                    int autoCap = autoKind && isCellular() ? 12000 : 30000;
                    if (autoKind && r.optInt("base") > autoCap) { try { r.put("base", autoCap); } catch (org.json.JSONException ignored) {} }
                    final int adaptTo = autoKind && r.optInt("rate") > autoCap && !action.startsWith("adapt ") ? autoCap : 0;
                    qualityInfo = r; displayRate(r.optInt("fps",60));
                    if (fitting) { currentDisplayOutput = r.optInt("output",out); loadDisplays(); }
                    if (action.startsWith("fps ") && qualityPage==4) qualityNavigate(1);
                    int mbps = r.optInt("rate") / 1000;
                    int choice = java.util.Arrays.asList(Q_KIND).indexOf(r.optString("kind"));
                    String label = choice < 0 ? "" : Q_NAMES[choice];
                    qualityButton.setText("画质：" + label + "  " + bitrateLabel(r.optInt("rate")) + "M  ›");
                    if (choice == 5) prefs.edit().putInt("quality_custom_m", mbps).apply();
                    if (displayChange) { resetViewZoom(); if (qualityPage > 1) qualityNavigate(1); }
                    if (adaptTo > 0) ui.post(() -> { if (connected && qualityInfo == r) requestQuality("adapt " + adaptTo); });
                } else if (!adapting && (qualityPage != 0 || displayChange)) {
                    if (fitting) loadDisplays();
                    toast(fitting ? "虚拟屏切换未确认，请检查显示屏列表" : "画质设置未确认，请刷新重试");
                }
                if (displayChange) restartVideoStream();
                renderQuality();
            });
        }, "quality").start();
    }
    TextView qualityRow(String title, boolean selected, Runnable click) {
        TextView row = new TextView(this);
        row.setText((selected ? "✓  " : "") + title);
        row.setTextSize(12); row.setGravity(Gravity.CENTER_VERTICAL);
        row.setTextColor(selected ? C_ACCENT : (click == null ? C_MUTED : C_TEXT));
        row.setBackground(bg(selected ? C_ACCENT_SOFT : C_MENU_BG, 8));
        row.setPadding(dp(9), dp(6), dp(6), dp(6)); row.setMinHeight(dp(38));
        if (click != null) row.setOnClickListener(v -> click.run());
        LinearLayout.LayoutParams lp = lp(-1, -2, 0); lp.topMargin = dp(3);
        qualityBody.addView(row, lp);
        return row;
    }
    void qualityCaption(String title) {
        TextView cap = new TextView(this); cap.setText(title); cap.setTextSize(11);
        cap.setTextColor(C_DARK); cap.setTypeface(Typeface.DEFAULT_BOLD);
        cap.setPadding(dp(6),dp(12),dp(4),dp(4));
        qualityBody.addView(cap, lp(-1,-2,0));
    }
    int chooseHz(JSONArray rows, int w, int h, int hz) {
        int best = 0; boolean sixty = false;
        for (int i=0; i<rows.length(); i++) {
            JSONArray m = rows.optJSONArray(i);
            if (m == null || m.optInt(0)!=w || m.optInt(1)!=h) continue;
            int r = m.optInt(2);
            if (r==hz) return r;
            if (r==60) sixty=true;
            best=Math.max(best,r);
        }
        return sixty ? 60 : best;
    }
    void applyMode(int w, int h, int hz) {
        if (switchingStream || qualityBusy) return;
        requestQuality("mode " + w + " " + h + " " + hz);
    }
    void renderQuality() {
        if (qualityPage == 0) return;
        if (qualityBody == null) {
            qualityBody = new LinearLayout(this); qualityBody.setOrientation(LinearLayout.VERTICAL);
            qualityBody.setPadding(dp(10),dp(10),dp(10),dp(12));
        }
        if (controlPanel.getChildAt(0) != qualityBody) {
            controlPanel.removeAllViews(); controlPanel.addView(qualityBody, new ScrollView.LayoutParams(-1,-2));
        }
        qualityBody.removeAllViews();
        String[] titles = {"", "画质", "分辨率", "被控端缩放", "远程帧率"};
        qualityRow("‹   " + titles[qualityPage] + (qualityBusy ? "  ·  处理中…" : ""),false,
            () -> qualityNavigate(qualityPage == 1 ? 0 : 1)).setTypeface(Typeface.DEFAULT_BOLD);
        if (qualityInfo == null) {
            if (!qualityBusy) qualityRow("重新读取画质", false, () -> requestQuality("get"));
            return;
        }
        JSONObject q = qualityInfo;
        JSONArray modes = q.optJSONArray("modes"), cur = q.optJSONArray("current"), orig = q.optJSONArray("original");
        JSONArray scales = q.optJSONArray("scales");
        int w=cur.optInt(0), h=cur.optInt(1), hz=cur.optInt(2), pct=q.optInt("scale");
        if (qualityPage == 2) {
            android.graphics.Point size = new android.graphics.Point();
            getWindowManager().getDefaultDisplay().getRealSize(size);
            int pw = w >= h ? Math.max(size.x,size.y) : Math.min(size.x,size.y), ph=size.x+size.y-pw;
            int pick = chooseHz(modes,pw,ph,hz);
            boolean virtual=q.optBoolean("virtual"), hasFit=q.optBoolean("hasFit");
            boolean same=w==pw && h==ph;
            qualityRow("跟随手机屏幕\n"+pw+" × "+ph+((pick==0 || virtual)?" · 虚拟屏":""), same,
                () -> {
                    if (same) {qualityNavigate(1);return;}
                    if (pick!=0) applyMode(pw,ph,pick);
                    else if (hasFit) toast("请先返回原屏");
                    else requestQuality("phone "+pw+" "+ph);
                });
            int ow=orig.optInt(0), oh=orig.optInt(1), orate=chooseHz(modes,ow,oh,orig.optInt(2));
            if (hasFit) qualityRow(virtual ? "跟随被控端\n"+ow+" × "+oh : "关闭手机虚拟屏并返回",false,()->requestQuality("host"));
            else qualityRow("跟随被控端\n"+ow+" × "+oh, w==ow && h==oh && hz==orate,
                orate==0 ? null : () -> applyMode(ow,oh,orate));
            qualityCaption("其他分辨率");
            java.util.HashSet<String> seen = new java.util.HashSet<>();
            for (int i=0; i<modes.length(); i++) {
                JSONArray m=modes.optJSONArray(i); int x=m.optInt(0),y=m.optInt(1);
                String key=x+" × "+y;
                if (seen.add(key)) qualityRow(key,x==w && y==h,()->applyMode(x,y,chooseHz(modes,x,y,hz)));
            }
            return;
        }
        if (qualityPage == 3) {
            for(int i=0;i<scales.length();i++) {
                int z=scales.optInt(i);
                qualityRow(z+"%",z==pct,()->{if (!switchingStream && pct!=z) requestQuality("scale "+z);});
            }
            return;
        }
        int target=q.optInt("fps",0);
        if (qualityPage == 4) {
            for(int f:new int[]{24,30,45,60,90,120,144}) {
                qualityRow(f+" fps",target==f,()->{ if (target!=f) requestQuality("fps "+f); });
            }
            qualityCaption("只调远程帧率，不改显示器刷新率。静止画面自动降帧。");
            return;
        }
        qualityCaption("被控端显示");
        qualityRow(w>0 ? "分辨率   "+w+" × "+h+"  ›" : "分辨率   不可用",false,w>0 ? ()->qualityNavigate(2) : null);
        qualityRow(scales.length()>0 ? "缩放   "+pct+"%  ›" : "缩放   不可用",false,scales.length()>0 ? ()->qualityNavigate(3) : null);
        qualityCaption("远程画面");
        qualityRow(target>0 ? "远程帧率   "+target+" fps  ›" : "远程帧率   不可用",false,target>0 ? ()->qualityNavigate(4) : null);
        int mbps=q.optInt("rate")/1000;
        String selected=q.optString("kind");
        qualityCaption("视频码率 · "+bitrateLabel(q.optInt("rate"))+" Mbps");
        for(int i=0;i<Q_NAMES.length;i++) {
            final int k=i; boolean checked=Q_KIND[i].equals(selected);
            String suffix=i==0 ? "（帧率优先）" : i==5 ? "" : "   "+Q_RATES[i]+" Mbps";
            qualityRow(Q_NAMES[i]+suffix,checked,()->{
                if (qualityBusy || checked) return;
                requestQuality(k==5 ? "custom "+prefs.getInt("quality_custom_m",16) : Q_KIND[k]);
            });
        }
        if (selected.equals("custom")) {
            TextView val=qualityRow(mbps+" / 300 Mbps",false,null); val.setTextColor(C_TEXT);
            android.widget.SeekBar bar=new android.widget.SeekBar(this);
            bar.setMax(299); bar.setProgress(mbps-1); bar.setEnabled(!qualityBusy);
            bar.setOnSeekBarChangeListener(new android.widget.SeekBar.OnSeekBarChangeListener() {
                public void onProgressChanged(android.widget.SeekBar b, int p, boolean user) {val.setText((p+1)+" / 300 Mbps");}
                public void onStartTrackingTouch(android.widget.SeekBar b) {}
                public void onStopTrackingTouch(android.widget.SeekBar b) {
                    if (b.getProgress()+1!=mbps) requestQuality("custom "+(b.getProgress()+1));
                }
            });
            qualityBody.addView(bar,lp(-1,42,0));
        }
    }

    void loadDisplays() {
        if (recovery.pending()) return;
        final int generation=restartId;
        final String tok = token, host = activeHost;
        final int port = activePort;
        if (tok == null || host == null) return;
        new Thread(() -> {
            SSLSocket s = null;
            try {
                s = openTls(host, port); s.setSoTimeout(12000);
                writeLine(s.getOutputStream(), "DISPLAYS " + tok);
                JSONObject r = new JSONObject(readLine(s.getInputStream()));
                if (r.optBoolean("ok")) {
                    final JSONArray arr = r.optJSONArray("displays");
                    final int cur = r.optInt("current", 0);
                    ui.post(() -> {
                        if (generation!=restartId || !connected || !tok.equals(token)) return;
                        displayList = arr != null ? arr : new JSONArray();
                        currentDisplayOutput = cur;
                        updateDisplaySection();
                        if (qualityInfo == null) requestQuality("auto");
                    });
                }
            } catch (Exception ignored) { }
            finally { closeQuietly(s); }
        }, "displays").start();
    }
    void updateDisplaySection() {
        if (displaySection == null) return;
        displaySection.removeAllViews();
        int n = displayList.length();
        if (n == 0) return;
        if (n == 1) {
            JSONObject d = displayList.optJSONObject(0);
            String name = d == null ? "显示屏一" : d.optString("name", "显示屏一");
            TextView info = new TextView(this);
            info.setText("当前显示器：" + name);
            info.setTextColor(C_SUB); info.setTextSize(11);
            info.setPadding(dp(6), dp(4), dp(4), dp(4));
            displaySection.addView(info, new LinearLayout.LayoutParams(-1, -2));
            return;
        }
        TextView cap = new TextView(this);
        cap.setText("切换显示屏"); cap.setTextColor(C_MUTED); cap.setTextSize(10);
        cap.setPadding(dp(6), dp(5), dp(4), dp(2));
        displaySection.addView(cap, new LinearLayout.LayoutParams(-1, -2));
        for (int i = 0; i < n; i++) {
            JSONObject d = displayList.optJSONObject(i);
            if (d == null) continue;
            final int id = d.optInt("id", i);
            String name = d.optString("name", "显示屏" + (i + 1));
            boolean cur = id == currentDisplayOutput;
            LinearLayout line = new LinearLayout(this);
            line.setOrientation(LinearLayout.HORIZONTAL);
            line.setGravity(Gravity.CENTER_VERTICAL);
            line.setBackground(bg(cur ? C_ACCENT : C_MENU_BG, 9));
            TextView row = new TextView(this);
            row.setText(name); row.setTextSize(12); row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(dp(10), 0, dp(6), 0);
            row.setTextColor(cur ? Color.WHITE : C_TEXT);
            row.setOnClickListener(v -> { hideSidePanel(); if (id != currentDisplayOutput) switchDisplay(id); });
            line.addView(row, new LinearLayout.LayoutParams(0, -1, 1f));
            LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, dp(36));
            rp.setMargins(0, dp(3), 0, 0);
            displaySection.addView(line, rp);
        }
    }
    void switchDisplay(final int target) {
        if (recovery.pending() || switchingStream || qualityBusy) { toast("正在设置，请稍候"); return; }
        if (recovery.pending()) return;
        final int generation=restartId;
        final String tok = token, host = activeHost;
        final int port = activePort;
        if (tok == null || host == null) return;
        switchingStream = true;
        final int id=restartId;
        new Thread(() -> {
            JSONObject result=null;
            try(SSLSocket s=openTls(host,port)) {
                s.setSoTimeout(15000);
                if (id!=restartId) return;
                writeLine(s.getOutputStream(),"SWITCH "+tok+" "+target);
                result=new JSONObject(readLine(s.getInputStream()));
            } catch(Exception ignored) { }
            final JSONObject o=result;
            ui.post(() -> {
                if(id!=restartId || !connected || !tok.equals(token)) return;
                if(o!=null && o.optBoolean("ok")) {
                    currentDisplayOutput=o.optInt("output",target);
                    resetQuality(); requestQuality("get"); updateDisplaySection();
                    toast("已切换到 "+displayName(currentDisplayOutput));
                } else toast("切换未确认，请刷新显示屏列表");
                restartVideoStream();
            });
        },"switch").start();
    }
    String displayName(int id) {
        for (int i = 0; i < displayList.length(); i++) {
            JSONObject d = displayList.optJSONObject(i);
            if (d != null && d.optInt("id", -1) == id) return d.optString("name", "显示屏");
        }
        return "显示屏";
    }

    void restartVideoStream() {
        if (!connected || recovery.pending()) return;
        int id=++restartId;
        String route=activeHost;
        switchingStream=true;
        retire(streamSocket,videoSource); streamSocket=null;videoSource=null;
        new Thread(() -> {
            try {
                Thread.sleep(700);
                if (id!=restartId) return;
                VideoRoute link=dialRoute(route);SSLSocket ss=link.socket;
                ui.post(() -> {
                    if (id!=restartId) { retire(ss); return; }
                    streamSocket=ss; videoW=videoH=0; surface.setVideoSize(0,0);
                    switchingStream=false; streamRunning=true; startDecoder(link);
                });
            } catch(Exception ex) { ui.post(() -> { if (id==restartId) recover(false); }); }
        },"restream").start();
    }

    void showKeyboard() { showPhoneKeyboard(); }
    void showPhoneKeyboard() {
        clearPcMods();
        pcKeyboard.setVisibility(View.GONE);
        keyScroll.setVisibility(View.GONE);
        keyBar.setVisibility(View.VISIBLE);
        bottomBar.setVisibility(View.VISIBLE);
        keyEdit.requestFocus();
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.showSoftInput(keyEdit, InputMethodManager.SHOW_IMPLICIT);
    }
    void showPcKeyboard() {
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(keyEdit.getWindowToken(), 0);
        keyEdit.clearFocus();
        bottomBar.setVisibility(View.GONE);
        pcKeyboard.setVisibility(View.VISIBLE);
    }
    boolean hideInputPanels() {
        if (pcKeyboard != null && pcKeyboard.getVisibility() == View.VISIBLE) { clearPcMods(); pcKeyboard.setVisibility(View.GONE); return true; }
        if (bottomBar == null || bottomBar.getVisibility() != View.VISIBLE) return false;
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(keyEdit.getWindowToken(), 0);
        keyEdit.clearFocus();
        if (keyBar.getVisibility() == View.VISIBLE) keyBar.setVisibility(View.GONE);
        if (keyScroll.getVisibility() == View.VISIBLE) keyScroll.setVisibility(View.GONE);
        bottomBar.setVisibility(View.GONE);
        return true;
    }
    void sendCommittedText() {
        String t = keyEdit.getText().toString();
        if (t.isEmpty()) return;
        StringBuilder hex = new StringBuilder();
        for (byte b : t.getBytes(StandardCharsets.UTF_8)) hex.append(String.format("%02x", b));
        sendInput("t " + hex);
        keyEdit.setText("");
    }
    void runCombo(final int... vks) {
        new Thread(() -> {
            for (int vk : vks) sendInput("k " + vk + " d");
            try { Thread.sleep(30); } catch (Exception ignored) {}
            for (int i = vks.length - 1; i >= 0; i--) sendInput("k " + vks[i] + " u");
        }).start();
    }
    void pressKey(final int vk) {
        new Thread(() -> { sendInput("k " + vk + " d"); try { Thread.sleep(25); } catch (Exception ignored) {} sendInput("k " + vk + " u"); }).start();
    }

    void show(String text) {
        ui.post(() -> {
            if (status != null) status.setText(text);
            if (connLabel != null && connected) connLabel.setText(text);
        });
    }
    void toast(String msg) { ui.post(() -> { if (status != null) status.setText(msg); android.widget.Toast.makeText(this, msg, android.widget.Toast.LENGTH_SHORT).show(); }); }
    void updateAccountLabel() {
        String user = prefs.getString("account_user", "");
        boolean logged = prefs.contains("account_token") && !user.isEmpty();
        boolean hasServer = prefs.contains("server_url") && !prefs.getString("server_url", "").isEmpty();
        if (accountLabel != null) accountLabel.setText(logged ? "已登录：" + user + " · 连接历史自动同步"
                : (hasServer ? "未登录 · 登录后同步连接历史" : "局域网模式 · 账号同步需配置服务器"));
        if (accountBtn != null) accountBtn.setText(logged ? user : "账号");
    }

    void doConnect() {
        final String code = codeEdit.getText().toString().trim();
        final String pwd = pwdEdit.getText().toString().trim();
        if (!code.matches("[0-9]{9}") || !pwd.matches("[0-9]{6}")) { toast("请输入 9 位设备码和 6 位电脑密码"); return; }
        doConnectInternal(code, pwd, false);
    }
    void doRequestConnect(String code) {
        if (!code.matches("[0-9]{9}")) { toast("请输入 9 位设备码"); return; }
        doConnectInternal(code, "", true);
    }
    // UI owns transitions. Worker replies are valid for exactly one generation.
    static final class Recovery {
        private volatile int generation;
        private volatile long deadline;
        private int failures;
        boolean pending() { return deadline != 0; }
        boolean expired(long now) { return pending() && now >= deadline; }
        boolean current(int id) { return generation == id && pending(); }
        int begin(long now) {
            if (!pending()) { deadline = now + 60000; return reroute(); }
            return generation;
        }
        int reroute() { failures = 0; return ++generation; }
        int retry() { failures = Math.min(5, failures + 1); return ++generation; }
        int delay() { return failures == 0 ? 0 : Math.min(5000, 250 << failures); }
        void cancel() { deadline = 0; ++generation; }
        boolean ready(int id, long now) {
            if (!current(id) || expired(now)) return false;
            cancel(); return true;
        }
    }
    static final class NetChange {
        private Object current;
        private boolean known;
        boolean update(Object value) {
            boolean changed = known && !java.util.Objects.equals(current, value);
            current = value; known = true; return changed;
        }
        boolean lost(Object value) { return value.equals(current) && update(null); }
    }
    static final class InputPipe {
        private final java.util.ArrayDeque<String> lines=new java.util.ArrayDeque<>();
        private boolean closed;
        synchronized void add(String line){
            if(closed)return;
            // Only coalesce adjacent positions. A click/key/wheel is an ordering barrier.
            if(line.startsWith("p ") && !lines.isEmpty() && lines.peekLast().startsWith("p "))lines.removeLast();
            lines.addLast(line);notifyAll();
        }
        synchronized void end(){closed=true;lines.clear();notifyAll();}
        synchronized String batch() throws InterruptedException {
            while(!closed && lines.isEmpty())wait();
            if(closed)return null;
            StringBuilder b=new StringBuilder(lines.removeFirst());
            while(b.length()<1024 && !lines.isEmpty())b.append('\n').append(lines.removeFirst());
            return b.toString();
        }
    }
    final Recovery recovery = new Recovery();
    final NetChange network = new NetChange();
    android.net.ConnectivityManager connectivity;
    volatile int sessionEpoch;
    volatile InputPipe inputPipe;
    volatile int restartId;
    long now46() { return android.os.SystemClock.elapsedRealtime(); }
    final android.net.ConnectivityManager.NetworkCallback networkEvents = new android.net.ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(android.net.Network n) {
            if (network.update(n)) changedNetwork();
        }
        @Override public void onLost(android.net.Network n) {
            if (network.lost(n)) changedNetwork();
        }
    };
    void monitorNetwork() {
        try {
            connectivity = getSystemService(android.net.ConnectivityManager.class);
            network.update(connectivity.getActiveNetwork());
            connectivity.registerDefaultNetworkCallback(networkEvents, ui);
        } catch (RuntimeException e) { connectivity = null; }
    }
    void changedNetwork() {
        localFound.clear(); paths.clear();
        if (connected) recover(true);
        else if (presenceRunning) refreshPresenceNow();
    }
    void retire(Closeable... sockets) {
        new Thread(() -> { for (Closeable s : sockets) closeQuietly(s); }, "release-links").start();
    }
    void dropLinks() {
        ++restartId;
        streamRunning = false; switchingStream = false;
        InputPipe old = inputPipe; inputPipe = null;
        if (old != null) old.end();
        SSLSocket ls=loginSocket, ss=streamSocket, ins=inputSocket, cs;
        synchronized(cursorShapes) {
            cs=cursorSocket; loginSocket=streamSocket=inputSocket=cursorSocket=null;
        }
        retire(ls,ss,ins,cs,videoSource);videoSource=null;
        touch.h.removeCallbacks(touch.longPress);
        clearPcMods(); cursorShape=null; cursorShapes.clear(); cursorVisible=true;
        qualitySeq++; qualityBusy=false; fpsControl.reset();
    }
    void linkLost(SSLSocket failed) {
        ui.post(() -> {
            if (!connected || failed == null) return;
            if (failed == streamSocket && switchingStream) return;
            if (failed == streamSocket || failed == inputSocket || failed == loginSocket) recover(false);
        });
    }
    final Runnable deadlineCheck = () -> {
        if (connected && recovery.pending()) disconnect("重连超时，请重新进入桌面");
    };
    void recover(boolean newNetwork) {
        if (!connected || token == null) return;
        if (!recovery.pending()) {
            recovery.begin(now46()); ui.postDelayed(deadlineCheck,60000);
            AppLog.i("yuankong", "recovery started");
        }
        dropLinks();
        int id = newNetwork ? recovery.reroute() : recovery.retry();
        scheduleRecovery(id, newNetwork ? 250 : recovery.delay());
    }
    void scheduleRecovery(int id, int wait) {
        if (!recovery.current(id)) return;
        if (recovery.expired(now46())) { deadlineCheck.run(); return; }
        connLabel.setText("连接中断，正在重连…  ·  取消");
        connLabel.setVisibility(View.VISIBLE); connLabel.bringToFront();
        ui.postDelayed(() -> {
            if (!recovery.current(id)) return;
            if (recovery.expired(now46())) { deadlineCheck.run(); return; }
            if (connectivity != null && network.current == null) {
                connLabel.setText("等待网络恢复…  ·  取消");
                return;
            }
            final String code=activeCode, session=token;
            new Thread(() -> resumeChannels(id,code,session),"resume-session").start();
        },wait);
    }
    // Reuse only the existing session. Never resend a password or repeat REQUEST.
    void resumeChannels(int id,String code,String session) {
        SSLSocket video=null, input=null;
        try {
            if (!recovery.current(id)) return;
            localFound.remove(code);
            String target=resolveHost(code);
            if (!recovery.current(id)) return;
            JSONObject displays;
            try (SSLSocket check=openTls(target,9460)) {
                if (!recovery.current(id)) return;
                check.setSoTimeout(8000);
                writeLine(check.getOutputStream(),"DISPLAYS "+session);
                displays=new JSONObject(readLine(check.getInputStream()));
            }
            if ("unauthorized".equals(displays.optString("error"))) {
                ui.post(() -> { if (recovery.current(id)) disconnect("会话已失效，请重新连接"); });
                return;
            }
            if (!displays.optBoolean("ok")) throw new java.io.IOException();
            if (!recovery.current(id)) return;
            input=openTls(target,9460);
            if (!recovery.current(id)) return;
            writeLine(input.getOutputStream(),"INPUT "+session);
            VideoRoute link=dialRoute(target);video=link.socket;
            final SSLSocket ss=video, ins=input;
            ui.post(() -> {
                if (!recovery.current(id) || !session.equals(token) || recovery.expired(now46())) {
                    retire(ss,ins); return;
                }
                activeHost=target; streamSocket=ss; inputSocket=ins; streamRunning=true;
                displayList=displays.optJSONArray("displays");
                if (displayList==null) displayList=new JSONArray();
                currentDisplayOutput=displays.optInt("current",0);
                updateDisplaySection(); rttMs=0;
                startInput(ins); connectCursor(ins, target, session);
                startDecoder(link);
            });
            video=input=null;
        } catch (Exception e) {
            ui.post(() -> { if (recovery.current(id)) scheduleRecovery(recovery.retry(),recovery.delay()); });
        } finally { closeQuietly(video); closeQuietly(input); }
    }
    void frameReady(SSLSocket video,int id) {
        if (streamSocket != video || !recovery.ready(id,now46())) return;
        ui.removeCallbacks(deadlineCheck); connLabel.setVisibility(View.GONE);
        AppLog.i("yuankong", "recovery frame ready " + (videoSource==null?"—":videoSource.label()));
        requestQuality("get");
        final SSLSocket owner=inputSocket;
        final String route=activeHost, code=activeCode;
        // The original LOGIN heartbeat is gone. Measure a ROUTE round trip on
        // a pinned TLS channel, excluding DNS, TLS and relay setup time.
        new Thread(() -> {
            while (owner == inputSocket && connected) {
                try (SSLSocket p=openTls(route,9460)) {
                    p.setSoTimeout(3500);
                    long t=System.nanoTime(); writeLine(p.getOutputStream(),"ROUTE "+code);
                    if (new JSONObject(readLine(p.getInputStream())).optBoolean("ok") && inputSocket==owner)
                        rttMs=(System.nanoTime()-t)/1000000.0;
                } catch(Exception ignored) { }
                try { Thread.sleep(10000); } catch(InterruptedException e) { return; }
            }
        },"resume-rtt").start();
    }
    void startInput(SSLSocket socket) {
        InputPipe pipe=new InputPipe(); inputPipe=pipe;
        new Thread(() -> {
            try {
                OutputStream out=socket.getOutputStream();
                while (socket==inputSocket) {
                    String line=pipe.batch();
                    if (line==null || socket!=inputSocket) return;
                    writeLine(out,line);
                }
            } catch(Exception e) { linkLost(socket); }
        },"input-writer").start();
        new Thread(() -> {
            try { socket.getInputStream().read(); } catch(Exception ignored) { }
            linkLost(socket);
        },"input-eof").start();
    }
    void connectCursor(SSLSocket owner, String route, String session) {
        new Thread(() -> {
            int delay=350;
            while (inputSocket==owner) {
                SSLSocket cs=null;
                try {
                    cs=openTls(route,9460);
                    if (inputSocket!=owner) return;
                    writeLine(cs.getOutputStream(),"CURSOR "+session);
                    synchronized (cursorShapes) {
                        if (inputSocket!=owner) return;
                        cursorSocket=cs;
                    }
                    readCursorStream(cs);
                } catch(Exception ignored) { } finally { closeQuietly(cs); }
                if (inputSocket!=owner) return;
                try { Thread.sleep(delay); } catch(InterruptedException e) { return; }
                delay=Math.min(delay*2,5000);
            }
        },"cursor").start();
    }
    void heartbeat(SSLSocket ls) {
        new Thread(() -> {
            try {
                ls.setSoTimeout(4500);
                while (loginSocket==ls) {
                    long t=System.nanoTime(); writeLine(ls.getOutputStream(),"PING");
                    if (!"PONG".equals(readLine(ls.getInputStream()))) break;
                    if (loginSocket==ls) rttMs=(System.nanoTime()-t)/1000000.0;
                    Thread.sleep(1000);
                }
            } catch(Exception ignored) { }
            linkLost(ls);
        },"ping").start();
    }
    void doConnectInternal(final String code, final String pwd, final boolean request) {
        final String portText = portEdit.getText().toString().trim();
        final int port;
        try { port = Integer.parseInt(portText); } catch (Exception e) { toast("端口不对"); return; }
        prefs.edit().putString("last_code", code).apply();
        disconnect("");
        show(request ? "正在发送连接申请…" : "正在解析设备…");
        final int epoch=sessionEpoch;
        new Thread(() -> {
            SSLSocket login=null;
            try {
                String target=resolveHost(code);
                if (epoch!=sessionEpoch) return;
                show(request ? "等待对方接受申请…" : "正在连接…");
                SSLSocket ls=login=openTls(target,port);
                if (epoch!=sessionEpoch) return;
                ls.setSoTimeout(request?45000:12000);
                detectDecoderCaps();
                String capArg = clientCodecs + " " + (clientHdrCodecs.isEmpty() ? "-" : clientHdrCodecs);
                if (request) writeLine(ls.getOutputStream(), "REQUEST " + code + " " + capArg);
                else writeLine(ls.getOutputStream(), "LOGIN " + code + " " + pwd + " " + capArg);
                JSONObject resp = new JSONObject(readLine(ls.getInputStream()));
                if (!resp.optBoolean("ok")) {
                    if("too_many".equals(resp.optString("error")))throw new Exception("请求过于频繁，请稍后重试");
                    if (request) {
                        String er = resp.optString("error", "");
                        throw new Exception(er.contains("no_such") ? "设备码不存在" : "对方拒绝或等待超时");
                    }
                    throw new Exception("设备码或密码错误");
                }
                final String session=resp.getString("token");
                ui.post(() -> {
                    if (epoch!=sessionEpoch) { retire(ls); return; }
                    loginSocket=ls; token=session;
                    negotiatedCodec = resp.optString("codec", "h264");
                    if (!negotiatedCodec.equals("av1") && !negotiatedCodec.equals("hevc") && !negotiatedCodec.equals("h264")) negotiatedCodec = "h264";
                    hostPointer = resp.optBoolean("hp", false);
                    deviceName = resp.optString("device", target);
                    connected=true; sessionStartMs=now46(); rttMs=0;
                    recordSuccess(code, deviceName, request ? "" : pwd, target.split("\\|",-1)[1], portText, request);
                    saveWakeInfo(code, resp);
                    activeHost = target; activePort = port; activeCode = code;
                    setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR);
                    root.setBackgroundColor(Color.BLACK); panel.setVisibility(View.GONE); toolbar.setVisibility(View.VISIBLE);
                    connLabel.setVisibility(View.GONE);
                    controlPanel.setVisibility(View.GONE);
                    toolbarTucked = false; dockLeft = false; toolbar.setAlpha(1f); toolbar.post(() -> placeToolbar());
                    netBar.setVisibility(showNetBar ? View.VISIBLE : View.GONE);
                    setNet("—", "—·—", "—", "—", "—", "—", "—", "—");
                    applySystemBars();
                    privacyOn = false; lockOn = false; updatePrivacyToggle(); updateLockOnToggle(); updatePipParams();
                    resetViewZoom();
                    heartbeat(ls);
                    if (!session.equals(updatePromptedSession)) { updatePromptedSession = session; checkHostUpdatePrompt(target, session); }
                    new Thread(() -> {
                        SSLSocket video=null,input=null;
                        try {
                            if (loginSocket!=ls) return;
                            input=openTls(target,port);
                            if (loginSocket!=ls) return;
                            writeLine(input.getOutputStream(),"INPUT "+session);
                            VideoRoute link=dialRoute(target);video=link.socket;
                            final SSLSocket ss=video,ins=input;
                            ui.post(() -> {
                                if (loginSocket!=ls) { retire(ss,ins); return; }
                                streamSocket=ss; inputSocket=ins; streamRunning=true;
                                startInput(ins); connectCursor(ins,target,session);
                                loadDisplays(); startDecoder(link);
                            });
                            video=input=null;
                        } catch(Exception e) { linkLost(ls); }
                        finally { closeQuietly(input); closeQuietly(video); }
                    },"session-links").start();
                });
                login=null;
            } catch (Exception e) {
                final String msg=friendly(e);
                ui.post(() -> { if (epoch==sessionEpoch) { disconnect(""); toast(msg); } });
            } finally { closeQuietly(login); }
        }, "connect").start();
    }
    String friendly(Exception e) {
        String m = e.getMessage() == null ? e.toString() : e.getMessage();
        if (m.contains("code_or_password") || m.contains("设备码或密码")) return "设备码或密码错误";
        if (m.contains("timeout") || m.contains("timed out")) return "连接超时，检查主机和端口";
        if (m.contains("untrusted host")) return "主机证书不匹配";
        if (m.contains("设备码不存在")) return "设备码不存在";
        if (m.contains("对方拒绝或等待超时")) return "对方拒绝或等待超时";
        return "连接失败：" + m;
    }

    static int le32(byte[] b, int o) { return (b[o] & 255) | ((b[o+1] & 255) << 8) | ((b[o+2] & 255) << 16) | ((b[o+3] & 255) << 24); }
    static int le16(byte[] b, int o) { return (b[o] & 255) | ((b[o+1] & 255) << 8); }
    void readCursorStream(SSLSocket s) {
        try {
            DataInputStream in = new DataInputStream(new java.io.BufferedInputStream(s.getInputStream()));
            byte[] head = new byte[4];
            while (cursorSocket == s) {
                in.readFully(head);
                if (le32(head, 0) != 0x43555253) break;
                int type = in.readUnsignedByte();
                if (type == 1) {
                    byte[] h = new byte[22]; in.readFully(h);
                    int id = le32(h, 0), stype = le32(h, 4);
                    int w = le16(h, 8), ht = le16(h, 10), pitch = le16(h, 12);
                    int hx = (short) le16(h, 14), hy = (short) le16(h, 16);
                    int len = le32(h, 18);
                    if (len < 0 || len > 2000000 || w <= 0 || ht <= 0 || w > 256 || ht > 256) break;
                    byte[] raw = new byte[len]; in.readFully(raw);
                    CursorShape cs = decodeCursor(stype, w, ht, pitch, hx, hy, raw);
                    if (cursorSocket==s && cs != null && cs.bmp != null) cursorShapes.put(id, cs);
                } else if (type == 4) {
                    byte[] b = new byte[4]; in.readFully(b);
                    final int id = le32(b, 0);
                    ui.post(() -> { if (cursorSocket!=s) return; if (cursorShape != null) { cursorShape = null; if (touch != null) touch.invalidate(); } });
                } else if (type == 2) {
                    byte[] b = new byte[9]; in.readFully(b);
                    final int vis = b[4] & 255;
                    final int sid = le32(b, 5);
                    ui.post(() -> {
                        if (cursorSocket!=s) return;
                        boolean newVis = vis != 0;
                        CursorShape newShape = (sid == CURS_DEFAULT_ID) ? null : cursorShapes.get(sid);
                        if (cursorVisible != newVis || cursorShape != newShape) {
                            cursorVisible = newVis;
                            cursorShape = newShape;
                            if (touch != null) touch.invalidate();
                        }
                    });
                } else break;
            }
        } catch (Exception e) {
            if (cursorSocket == s) AppLog.i("yuankong", "cursor ended " + e.getClass().getSimpleName());
        } finally { closeQuietly(s); }
    }
    CursorShape finishShape(int[] px, int w, int ht, int hx, int hy, boolean outline) {
        int minX = w, minY = ht, maxX = -1, maxY = -1;
        for (int y = 0; y < ht; y++) {
            for (int x = 0; x < w; x++) {
                if (((px[y * w + x] >>> 24) & 255) != 0) {
                    if (x < minX) minX = x; if (x > maxX) maxX = x;
                    if (y < minY) minY = y; if (y > maxY) maxY = y;
                }
            }
        }
        if (maxX < minX || maxY < minY) return null;
        int tw = maxX - minX + 1, th = maxY - minY + 1;
        int[] tp = new int[tw * th];
        for (int y = 0; y < th; y++)
            System.arraycopy(px, (minY + y) * w + minX, tp, y * tw, tw);
        android.graphics.Bitmap bmp = android.graphics.Bitmap.createBitmap(tw, th, android.graphics.Bitmap.Config.ARGB_8888);
        bmp.setPixels(tp, 0, tw, 0, 0, tw, th);
        return new CursorShape(bmp, hx - minX, hy - minY, outline);
    }
    CursorShape decodeCursor(int stype, int w, int ht, int pitch, int hx, int hy, byte[] raw) {
        try {
            if (stype == 2) {
                int ch = ht / 2;
                if (ch <= 0 || pitch <= 0) return null;
                int[] px = new int[w * ch];
                for (int y = 0; y < ch; y++) {
                    int ro = y * pitch, rx = (ch + y) * pitch;
                    for (int x = 0; x < w; x++) {
                        int bit = 7 - (x & 7);
                        boolean and = ro + (x >> 3) < raw.length && (((raw[ro + (x >> 3)] & 255) >> bit) & 1) != 0;
                        boolean xor = rx + (x >> 3) < raw.length && (((raw[rx + (x >> 3)] & 255) >> bit) & 1) != 0;
                        px[y * w + x] = and ? 0 : (xor ? 0xFFFFFFFF : 0xFF000000);
                    }
                }
                return finishShape(px, w, ch, hx, hy, false);
            }
            int[] px = new int[w * ht];
            boolean anyAlpha = false;
            for (int y = 0; y < ht; y++) {
                int ro = y * pitch;
                for (int x = 0; x < w; x++) {
                    int o = ro + x * 4;
                    if (o + 3 >= raw.length) continue;
                    int b = raw[o] & 255, g = raw[o+1] & 255, r = raw[o+2] & 255, a = raw[o+3] & 255;
                    if (stype == 3) {
                        // DXGI MASKED_COLOR is an XOR cursor: RGB is the toggle colour, not BGRA alpha.
                        // Black pixels leave the desktop unchanged (transparent), bright pixels form the glyph.
                        int lum = Math.max(r, Math.max(g, b));
                        px[y * w + x] = (lum << 24) | (r << 16) | (g << 8) | b;
                    } else {
                        if (a != 0) anyAlpha = true;
                        px[y * w + x] = (a << 24) | (r << 16) | (g << 8) | b;
                    }
                }
            }
            if (stype != 3 && !anyAlpha)
                for (int i = 0; i < px.length; i++) if ((px[i] & 0xFFFFFF) != 0) px[i] |= 0xFF000000;
            return finishShape(px, w, ht, hx, hy, stype == 3);
        } catch (Throwable ignored) { return null; }
    }

    // TLS stream continues to carry the ordered sequence, so a gap can be
    // recovered on the same connection without resetting MediaCodec.
    static final class FastInput extends InputStream {
        static final class Frame {
            final byte[] data; final java.util.BitSet received=new java.util.BitSet(); int count;
            byte[] parity;
            Frame(int n){data=new byte[n];}
            boolean recover(){
                if(parity==null)return false;
                int total=(data.length+1151)/1152;int miss=-1,nmiss=0;
                for(int i=0;i<total;i++)if(!received.get(i)){miss=i;nmiss++;if(nmiss>1)return false;}
                if(nmiss!=1)return false;
                byte[] out=new byte[Math.min(1152,data.length-miss*1152)];
                for(int i=0;i<total;i++)if(i!=miss){
                    int o=i*1152,len=Math.min(1152,data.length-o);
                    for(int j=0;j<len;j++)out[j]^=data[o+j];
                }
                for(int j=0;j<out.length;j++)out[j]^=parity[j];
                System.arraycopy(out,0,data,miss*1152,out.length);
                received.set(miss);count+=out.length;return true;
            }
        }
        final java.util.Map<Integer,Frame> frames=new java.util.HashMap<>();
        final DatagramSocket udp; final DataInputStream control; final OutputStream ack;
        final SecretKeySpec key; int expected=1,queued; volatile boolean direct=true;
        byte[] current; int pos;
        FastInput(DatagramSocket u,SSLSocket s,byte[] k)throws Exception{
            udp=u;control=new DataInputStream(new java.io.BufferedInputStream(s.getInputStream()));
            ack=s.getOutputStream();key=new SecretKeySpec(k,"AES");
            Thread t=new Thread(this::receive,"p2p-video");t.setDaemon(true);t.start();
        }
        void receive(){
            try {
                Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
                byte[] b=new byte[1201];DatagramPacket p=new DatagramPacket(b,b.length);
                while(!udp.isClosed()){
                    p.setLength(b.length);udp.receive(p);
                    if(p.getLength()<29 || p.getLength()>1180)continue;
                    ByteBuffer h=ByteBuffer.wrap(b);
                    int id=h.getInt(),off=h.getInt(),n=h.getInt();
                    boolean parity=off==-1;
                    if(n<1 || n>6291456)continue;
                    int wantLen=parity?1152:Math.min(n-off,1152);
                    if(p.getLength()!=28+wantLen)continue;
                    if(!parity && (off<0 || off>=n || off%1152!=0))continue;
                    byte[] plain;
                    try {
                        cipher.init(Cipher.DECRYPT_MODE,key,new GCMParameterSpec(128,b,0,12));
                        plain=cipher.doFinal(b,12,p.getLength()-12);
                    } catch(java.security.GeneralSecurityException e){continue;}
                    synchronized(this){
                        if(id<expected || id-expected>96 || !direct)continue;
                        Frame f=frames.get(id);
                        if(f==null){if(queued+n>8*1024*1024)continue;frames.put(id,f=new Frame(n));queued+=n;}
                        if(f.data.length!=n)continue;
                        if(parity){
                            if(f.parity!=null)continue;
                            f.parity=plain;f.recover();
                        } else {
                            if(f.received.get(off/1152))continue;
                            System.arraycopy(plain,0,f.data,off,plain.length);f.received.set(off/1152);f.count+=plain.length;
                            f.recover();
                        }
                        if(f.count==n)notifyAll();
                    }
                }
            } catch(Exception ignored){} finally {udp.close();}
        }
        synchronized void feedback(int op,int id)throws java.io.IOException{
            ack.write(ByteBuffer.allocate(5).put((byte)op).putInt(id).array());ack.flush();
        }
        synchronized byte[] await(int id)throws java.io.IOException{
            long end=android.os.SystemClock.elapsedRealtime()+70;
            boolean asked=false;
            while(!udp.isClosed()){
                Frame f=frames.get(id);
                if(f!=null && f.data.length==f.count){frames.remove(id);queued-=f.count;expected++;return f.data;}
                long now=android.os.SystemClock.elapsedRealtime();
                if(!asked && now>=end){
                    try{feedback(3,id);}catch(java.io.IOException ignored){}
                    asked=true; end=now+340;
                } else if(asked && now>=end) break;
                long left=end-now;if(left<=0)continue;
                try{wait(left);}catch(InterruptedException ex){throw new java.io.InterruptedIOException();}
            }
            return null;
        }
        public void close(){direct=false;udp.close();synchronized(this){frames.clear();notifyAll();}}
        byte[] next()throws java.io.IOException{
            while(true){
                int id=control.readInt(),n=control.readInt();
                if(n<0 || n>33554560)throw new java.io.IOException("bad stream size");
                if(n>0){
                    close();if(id!=expected++)throw new java.io.IOException("bad stream order");
                    byte[] bytes=new byte[n];control.readFully(bytes);return bytes;
                }
                if(!direct)continue;
                if(id!=expected)throw new java.io.IOException("bad frame index");
                byte[] part=await(id);
                if(part==null){close();feedback(1,id);continue;}
                if(id%4==0)feedback(0,id);return part;
            }
        }
        public int read(byte[] b,int off,int len)throws java.io.IOException{
            if(len==0)return 0;
            if(current==null || pos==current.length){current=next();pos=0;}
            int n=Math.min(len,current.length-pos);System.arraycopy(current,pos,b,off,n);pos+=n;return n;
        }
        public int read()throws java.io.IOException{byte[] b=new byte[1];read(b,0,1);return b[0]&255;}
    }
    static InputStream startVideo(SSLSocket s,String session,boolean relay)throws Exception{
        DatagramSocket u=null;
        try {
            byte[] proof=null;
            if(relay)try {
                u=new DatagramSocket();u.setReceiveBufferSize(4<<20);u.setSoTimeout(550);
                byte[] q=new byte[42];new SecureRandom().nextBytes(q);
                ByteBuffer.wrap(q).putInt(0x4d423435);
                InetAddress hub=InetAddress.getByName(srvRelayHost);
                u.send(new DatagramPacket(q,q.length,hub,srvRelayPort));
                DatagramPacket reply=new DatagramPacket(new byte[64],64);u.receive(reply);
                if(reply.getLength()==42 && reply.getAddress().equals(hub) && reply.getPort()==srvRelayPort &&
                   java.util.Arrays.equals(java.util.Arrays.copyOf(q,16),java.util.Arrays.copyOf(reply.getData(),16)))proof=reply.getData();
            }catch(Exception ignored){}
            if(proof==null){writeLine(s.getOutputStream(),"STREAM "+session);return s.getInputStream();}
            s.setSoTimeout(9000);
            writeLine(s.getOutputStream(),"FAST "+session+" "+hexBytes(proof,0,42));
            JSONObject offer=new JSONObject(readLine(s.getInputStream()));
            if(offer.has("key")){
                String reply="NO";
                try{
                    InetAddress dst=InetAddress.getByName(offer.getString("ip"));int port=offer.getInt("port");
                    byte[] b=new byte[64];DatagramPacket p=new DatagramPacket(b,b.length);u.setSoTimeout(115);
                    for(int i=0;i<9;i++){
                        u.send(new DatagramPacket(new byte[]{77,86,52,53},4,dst,port));
                        try{p.setLength(b.length);u.receive(p);}catch(java.net.SocketTimeoutException ex){continue;}
                        if(p.getLength()==28 && ByteBuffer.wrap(b).getInt()==0x4d563435){reply="OK "+hexBytes(b,4,24);break;}
                    }
                }catch(Exception ignored){}
                writeLine(s.getOutputStream(),reply);
            }
            boolean ok=new JSONObject(readLine(s.getInputStream())).getBoolean("udp");
            s.setSoTimeout(0);
            if(!ok)return s.getInputStream();
            String hex=offer.getString("key");byte[] raw=new byte[32];
            for(int i=0;i<32;i++)raw[i]=(byte)Integer.parseInt(hex.substring(i*2,i*2+2),16);
            u.setSoTimeout(0);FastInput f=new FastInput(u,s,raw);u=null;return f;
        } finally {if(u!=null)u.close();}
    }
    // Both streams come from the same authenticated encoder feed. Switch only on an
    // identical compressed picture; clock offsets and per-connection queue stamps don't matter.
    static final class FrameJoin {
        private VideoPacket candidate;
        private final VideoPacket previous=new VideoPacket();
        private boolean cancelled;
        volatile boolean joined;
        synchronized boolean waiting(){return candidate!=null && !cancelled && !joined;}
        synchronized void cancel(){cancelled=true;candidate=null;notifyAll();}
        private boolean compare(VideoPacket a,VideoPacket b){
            if(a.pts<=0 || a.pts!=b.pts || a.size!=b.size || a.size<=0)return false;
            for(int i=0;i<a.size;i++)if(a.data[i]!=b.data[i])return false;
            return true;
        }
        synchronized boolean offer(VideoPacket p){
            if(cancelled || joined || p.pts<=0)return false;
            if(p.pts>previous.pts)candidate=p;
            else if(compare(previous,p))joined=true;
            return joined;
        }
        synchronized boolean accept(VideoPacket p){
            if(cancelled || joined)return false;
            if(candidate!=null && candidate.pts<=p.pts){
                joined=compare(candidate,p);candidate=null;notifyAll();
            }
            if(!joined){
                previous.pts=p.pts;previous.size=p.size;
                if(previous.data.length<p.size)previous.data=new byte[p.size];
                System.arraycopy(p.data,0,previous.data,0,p.size);
            }
            return joined;
        }
    }
    static final class Candidate {
        final VideoRoute route;
        final DataInputStream input;
        final FrameJoin join=new FrameJoin();
        Candidate(VideoRoute link,InputStream in){route=link;input=new DataInputStream(in);}
    }
    static final class VideoSource implements Closeable {
        final VideoRoute original;
        final String target,session;
        final InputStream media;
        final DataInputStream relay;
        volatile boolean stopped;
        volatile Candidate pending,active;
        volatile Thread monitor;
        VideoSource(VideoRoute original,String target,String session,InputStream media){
            this.original=original;this.target=target;this.session=session;this.media=media;
            relay=new DataInputStream(media);
        }
        boolean udp(){return media instanceof FastInput && ((FastInput)media).direct;}
        String path(){Candidate c=active;return c==null?original.path:c.route.path;}
        String label(){return VideoRoute.label(path(),active==null && udp());}
        boolean needsDirect(){return !stopped && active==null && "Relay".equals(original.path) && !udp();}
        void watch(){
            if(!"Relay".equals(original.path))return;
            monitor=new Thread(()->{
                int failed=0;
                while(!stopped && active==null){
                    try{Thread.sleep(VideoRoute.probeDelay(failed));}catch(InterruptedException e){return;}
                    if(!needsDirect())continue;
                    if(probe()){
                        while(!stopped && pending!=null && active==null){
                            try{Thread.sleep(100);}catch(InterruptedException e){return;}
                        }
                        if(active!=null || stopped)return;
                    }
                    failed=Math.min(3,failed+1);
                }
            },"video-direct-check");
            monitor.start();
        }
        boolean probe(){
            String[] p=target.split("\\|",-1);
            for(int i=1;i<=2 && needsDirect();i++){
                if(p[i].isEmpty())continue;
                VideoRoute link=null;Candidate c=null;
                try{
                    link=directChannel(p[0],p[i],i==1?"LAN":"IPv6",1100);
                    if(!needsDirect())return false;
                    link.socket.setSoTimeout(3000);
                    c=new Candidate(link,startVideo(link.socket,session,false));
                    synchronized(this){if(!needsDirect())return false;pending=c;}
                    long end=System.nanoTime()+6000000000L;
                    VideoPacket frame=new VideoPacket();
                    for(int n=0;!stopped && System.nanoTime()<end;n++){
                        frame.read(c.input);
                        if(n<2)continue;
                        link.socket.setSoTimeout(1500);
                        synchronized(c.join){
                            c.join.offer(frame);
                            while(c.join.waiting() && System.nanoTime()<end)c.join.wait(100);
                            if(c.join.joined)return true;
                            if(c.join.waiting()){c.join.cancel();break;}
                        }
                        link.socket.setSoTimeout(3000);
                    }
                }catch(Exception ignored){/* Leave the working video and input untouched. */}
                finally{
                    if(c!=null)c.join.cancel();
                    if(c==null || !c.join.joined){
                        synchronized(this){if(pending==c)pending=null;}
                        if(link!=null)closeSocket(link.socket);
                    }
                }
            }
            return false;
        }
        void read(VideoPacket p)throws java.io.IOException{
            Candidate next=active;
            if(next!=null){p.read(next.input);return;}
            boolean haveRelay=false;
            Candidate c=pending;
            if(c==null || !c.join.joined){
                p.read(relay);haveRelay=true;
                c=pending;
                if(c==null)return;
                synchronized(c.join){
                    // If the worker matched our previous AU during read, this relay AU
                    // has not been fed yet. Take its direct equivalent exactly once.
                    if(!c.join.joined){c.join.accept(p);return;}
                }
            }
            VideoPacket verified=new VideoPacket();
            try{
                verified.read(c.input);
                if(c.route.socket!=null)c.route.socket.setSoTimeout(12000);
            }catch(java.io.IOException ex){
                closeSocket(c.route.socket);pending=null;
                if(!haveRelay)p.read(relay);
                return;
            }
            p.pts=verified.pts;p.size=verified.size;p.cap=verified.cap;p.waitUs=verified.waitUs;p.data=verified.data;
            synchronized(this){
                if(stopped)throw new java.io.InterruptedIOException();
                active=c;pending=null;
            }
            closeSocket(original.socket);
        }
        static void closeSocket(Closeable c){try{if(c!=null)c.close();}catch(Exception ignored){}}
        public void close(){
            Candidate a,b;
            synchronized(this){if(stopped)return;stopped=true;a=active;b=pending;}
            Thread t=monitor;if(t!=null)t.interrupt();
            if(b!=null){b.join.cancel();closeSocket(b.route.socket);}
            if(a!=null)closeSocket(a.route.socket);
            closeSocket(original.socket);closeSocket(media);
        }
    }
    // One reader per stream; retain the largest AU buffer rather than allocating one per frame.
    static final class VideoPacket {
        final ByteBuffer header=ByteBuffer.allocate(28).order(ByteOrder.LITTLE_ENDIAN);
        byte[] data=new byte[65536];
        long pts,cap,waitUs; int size;
        void read(DataInputStream in) throws java.io.IOException {
            in.readFully(header.array(),0,4);
            int tag=header.getInt(0); size=tag & Integer.MAX_VALUE;
            if(size<=0 || size>32*1024*1024)throw new java.io.IOException("invalid video length");
            in.readFully(header.array(),4,tag<0?24:8);
            pts=header.getLong(4); cap=tag<0?header.getLong(12):0; waitUs=tag<0?header.getLong(20):0;
            if(data.length<size)data=new byte[Math.max(size,data.length*2)];
            in.readFully(data,0,size);
        }
    }
    static final class FrameWindow {
        int out,shown,dropped; double decode,age,gap,agap;
    }
    static final class FrameMeter {
        final java.util.LinkedHashMap<Long,Long> pending=new java.util.LinkedHashMap<>();
        long base,last=-1,lastRender,firstWait,lastOutput,lastArrival;
        int outputs,renders,skips,waiting;
        double ageMs,decodeMs,maxGapMs,maxArriveGapMs;
        long lastRecv;
        synchronized long arrive(long pts,long now){
            if(lastRecv!=0) maxArriveGapMs=Math.max(maxArriveGapMs,(now-lastRecv)/1e6);
            lastRecv=now;
            if(last<0)base=pts;
            last=Math.max(last+1,pts-base);
            if(waiting++==0)firstWait=now;
            lastArrival=now;
            pending.put(last,now);
            if(pending.size()>256)pending.remove(pending.keySet().iterator().next());
            return last;
        }
        synchronized boolean stalled(long now){
            return waiting>=3 && now-Math.max(firstWait,lastOutput)>4000000000L && now-lastArrival<1000000000L;
        }
        synchronized boolean output(long pts,long now,boolean visible){
            lastOutput=now; if(waiting>0)waiting--;
            Long t=pending.get(pts);
            if(t!=null && now>=t)decodeMs=smooth(decodeMs,(now-t)/1e6);
            if(!visible){pending.remove(pts); skips++;}
            outputs++;
            if(!visible || firstReleased)return false;
            firstReleased=true;return true;
        }
        private boolean firstReleased;
        static double smooth(double prev,double value){return prev==0?value:prev*.8+value*.2;}
        synchronized void render(long pts,long ns){
            Long t=pending.remove(pts);
            if(t==null)return;
            // Some codecs echo the media PTS instead of a monotonic render timestamp.
            // Count the callback, but never use a media timestamp as a latency sample.
            renders++;
            if(ns<t || ns<=lastRender || ns==pts*1000L || ns-t>10000000000L)return;
            if(lastRender!=0)maxGapMs=Math.max(maxGapMs,(ns-lastRender)/1e6);
            lastRender=ns;ageMs=smooth(ageMs,(ns-t)/1e6);
        }
        synchronized FrameWindow snapshot(){
            FrameWindow v=new FrameWindow();v.out=outputs;v.shown=renders;v.dropped=skips;
            v.decode=decodeMs;v.age=ageMs;v.gap=maxGapMs;v.agap=maxArriveGapMs;
            outputs=renders=skips=0;maxGapMs=0;maxArriveGapMs=0;return v;
        }
    }
    // The output consumer must never block on the next network read, especially on still desktops.
    static final class VideoDrain implements Runnable {
        interface Sink {
            boolean current(); void ready(); void resize(int w,int h); void failed();
        }
        final MediaCodec codec; final FrameMeter meter; final Sink sink;
        final Thread worker=new Thread(this,"video-output");
        volatile boolean running=true;
        VideoDrain(MediaCodec c,FrameMeter m,Sink s){codec=c;meter=m;sink=s;}
        void stop(){
            running=false;
            try{worker.join();}catch(InterruptedException ex){Thread.currentThread().interrupt();}
        }
        void emit(int index,long pts,boolean show){
            boolean visible=show && running && sink.current();
            boolean first=meter.output(pts,System.nanoTime(),visible);
            if(visible) codec.releaseOutputBuffer(index,System.nanoTime());
            else codec.releaseOutputBuffer(index,false);
            if(first)sink.ready();
        }
        public void run(){
            try {
                MediaCodec.BufferInfo info=new MediaCodec.BufferInfo();
                while(running && sink.current()){
                    int keep=-1;long pts=0;
                    for(int i=0;i<6;i++){
                        int o=codec.dequeueOutputBuffer(info,keep<0?15000:0);
                        if(o==MediaCodec.INFO_OUTPUT_FORMAT_CHANGED){
                            android.media.MediaFormat f=codec.getOutputFormat();
                            int w=f.getInteger("width",0),h=f.getInteger("height",0);
                            if(f.containsKey("crop-left") && f.containsKey("crop-right"))w=f.getInteger("crop-right")-f.getInteger("crop-left")+1;
                            if(f.containsKey("crop-top") && f.containsKey("crop-bottom"))h=f.getInteger("crop-bottom")-f.getInteger("crop-top")+1;
                            if(w>0 && h>0)sink.resize(w,h);
                            break;
                        }
                        if(o<0)break;
                        if((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG)!=0 || info.size==0){codec.releaseOutputBuffer(o,false);continue;}
                        // Keep all compressed references. Only retire superseded decoded images.
                        if(keep>=0)emit(keep,pts,false);
                        keep=o;pts=info.presentationTimeUs;
                    }
                    if(keep>=0)emit(keep,pts,true);
                    if(meter.stalled(System.nanoTime()))throw new IllegalStateException("decoder stalled");
                }
            }catch(RuntimeException ex){if(running && sink.current())sink.failed();}
        }
        void feed(VideoPacket p,long arrived) throws java.io.IOException {
            while(running && sink.current()){
                int index=codec.dequeueInputBuffer(10000);
                if(index<0){
                    if(System.nanoTime()-arrived>1500000000L)throw new java.io.IOException("decoder busy");
                    continue;
                }
                ByteBuffer b=codec.getInputBuffer(index);
                if(b==null || b.capacity()<p.size)throw new java.io.IOException("decoder capacity");
                b.clear();b.put(p.data,0,p.size);
                codec.queueInputBuffer(index,0,p.size,meter.arrive(p.pts,arrived),0);
                return;
            }
        }
    }
    void displayRate(int fps){
        if(android.os.Build.VERSION.SDK_INT<30)return;
        android.view.Surface sf=surface.getHolder().getSurface();
        if(sf!=null && sf.isValid())try{
            float r=targetRefresh>0?targetRefresh:0;
            sf.setFrameRate(r,android.view.Surface.FRAME_RATE_COMPATIBILITY_DEFAULT);
        }catch(RuntimeException ignored){}
    }
    void startDecoder(final VideoRoute link) {
        final SSLSocket s=link.socket;
        if(streamSocket!=s || !connected)return;
        final int id=recovery.generation;
        final String session=token,route=activeHost,codec=negotiatedCodec;
        displayRate(qualityInfo==null?60:qualityInfo.optInt("fps",60));
        streamThread=new Thread(() -> {
            MediaCodec mc=null; InputStream media=null; VideoDrain drain=null; VideoSource mediaOwner=null;
            try {
                if(streamSocket!=s)return;
                media=startVideo(s,session,"Relay".equals(link.path));
                s.setSoTimeout(12000);
                final VideoSource source=new VideoSource(link,route,session,media);
                mediaOwner=source;
                ui.post(()->{if(streamSocket==s && !source.stopped){videoSource=source;source.watch();}});
                android.view.Surface sf=surface.getHolder().getSurface();
                if(sf==null || !sf.isValid() || streamSocket!=s)throw new IllegalStateException("surface_not_ready");
                String mime=codec.equals("av1")?"video/av01":(codec.equals("hevc")?"video/hevc":"video/avc");
                mc=MediaCodec.createDecoderByType(mime);
                android.media.MediaFormat fmt=android.media.MediaFormat.createVideoFormat(mime,1280,720);
                fmt.setInteger(android.media.MediaFormat.KEY_MAX_INPUT_SIZE,4*1024*1024);
                if(android.os.Build.VERSION.SDK_INT>=30)fmt.setInteger(android.media.MediaFormat.KEY_LOW_LATENCY,1);
                mc.configure(fmt,sf,null,0);
                FrameMeter meter=new FrameMeter();
                mc.setOnFrameRenderedListener((c,pts,ns)->meter.render(pts,ns),ui);
                mc.start();
                drain=new VideoDrain(mc,meter,new VideoDrain.Sink(){
                    public boolean current(){return streamRunning && streamSocket==s;}
                    public void failed(){linkLost(s);}
                    public void ready(){ui.post(()->frameReady(s,id));}
                    public void resize(int w,int h){ui.post(()->{
                        if(!current())return;
                        videoW=w;videoH=h;surface.setVideoSize(w,h);touch.invalidate();updatePipParams();
                    });}
                });
                drain.worker.start();
                VideoPacket packet=new VideoPacket();
                long statT=now46(),lastLog=statT,bytes=0,cap=0,queue=0;
                int received=0;boolean promoted=false;
                while(streamRunning && streamSocket==s){
                    source.read(packet);
                    if(source.active!=null && !promoted){
                        promoted=true;
                        ui.post(()->{if(streamSocket==s && !source.stopped){
                            paths.put(route,source.path());
                            AppLog.i("yuankong","video direct ready "+source.path());
                        }});
                    }
                    drain.feed(packet,System.nanoTime());
                    received++;bytes+=packet.size;
                    cap=Math.max(cap,packet.cap);queue=Math.max(queue,packet.waitUs);
                    long now=now46(),ms=now-statT;
                    if(ms<500)continue;
                    FrameWindow v=meter.snapshot();
                    final double rx=received*1000.0/ms,shown=v.shown*1000.0/ms,mbps=bytes*8.0/1000/ms;
                    final long qms=queue/1000,cms=cap/1000,up=Math.max(0,now-sessionStartMs)/1000;
                    final String transport=source.label();
                    if(now-lastLog>=2000){
                        lastLog=now;
                        AppLog.i("yuankong",String.format(java.util.Locale.US,
                            "video %s %s rx=%.1f out=%.1f render=%.1f skip=%d decode=%.1fms receiveToSurface=%s gap=%s recvGap=%s cap=%dms q=%dms rtt=%.1fms",
                            transport,codec,rx,v.out*1000.0/ms,shown,v.dropped,v.decode,v.age>0?Math.round(v.age)+"ms":"—",v.gap>0?Math.round(v.gap)+"ms":"—",v.agap>0?Math.round(v.agap)+"ms":"—",cms,qms,rttMs));
                    }
                    ui.post(()->{
                        if(!connected || streamSocket!=s)return;
                        adaptStream(rx,mbps,qms);
                        long recNow=android.os.SystemClock.elapsedRealtime();
                        if("中继".equals(transport)){
                            if(relaySinceMs==0)relaySinceMs=recNow;
                            else if(recNow-relaySinceMs>=6000 && recNow-lastUdpRetryMs>=18000 && udpRecoverTries<2){
                                udpRecoverTries++; lastUdpRetryMs=recNow; relaySinceMs=0;
                                AppLog.i("yuankong","video udp recover try="+udpRecoverTries);
                                restartVideoStream();
                                return;
                            }
                        } else { relaySinceMs=0; if("UDP".equals(transport)) udpRecoverTries=0; }
                        if(netBar==null || !showNetBar)return;
                        java.util.Locale us=java.util.Locale.US;
                        setNet(String.format(us,"%02d:%02d:%02d",up/3600,(up/60)%60,up%60),transport+"·"+codecLabel(),
                            videoW>0?videoW+"×"+videoH:"—",String.format(us,"%.0ffps",shown),String.format(us,"%.1fM",mbps),
                            rttMs>0?String.format(us,"%.0fms",rttMs):"—",String.format(us,"%d/%d/%.0fms",cms,qms,v.decode),
                            v.out>0?String.format(us,"%.0f%%",v.dropped*100.0/v.out):"—");
                    });
                    statT=now;received=0;bytes=cap=queue=0;
                }
            }catch(Exception e){
                if(streamSocket==s)AppLog.w("yuankong","decoder ended "+e.getClass().getSimpleName());
            }finally{
                if(drain!=null)drain.stop();
                if(mc!=null){try{mc.stop();}catch(Exception ignored){}try{mc.release();}catch(Exception ignored){}}
                linkLost(s);closeQuietly(mediaOwner);closeQuietly(media);closeQuietly(s);
            }
        },"video-input");
        streamThread.start();
    }
    final java.util.HashSet<Integer> remoteKeys = new java.util.HashSet<>();
    final boolean[] remoteMouse = new boolean[3];
    int gamepadButtons, gamepadHat, padLtKey, padRtKey;
    float padLx, padLy, padRx, padRy, padLt, padRt;
    boolean gamepadSeen;

    boolean supportsPip() {
        return android.os.Build.VERSION.SDK_INT >= 26 && getPackageManager().hasSystemFeature(
                android.content.pm.PackageManager.FEATURE_PICTURE_IN_PICTURE);
    }

    android.app.PictureInPictureParams buildPipParams(boolean auto) {
        int w = videoW > 0 ? videoW : 16, h = videoH > 0 ? videoH : 9;
        double r = (double) w / Math.max(1, h);
        if (Double.isNaN(r) || r <= 0) r = 16.0 / 9.0;
        r = Math.max(0.42, Math.min(2.39, r));
        android.app.PictureInPictureParams.Builder b = new android.app.PictureInPictureParams.Builder()
                .setAspectRatio(new android.util.Rational((int) Math.round(r * 1000), 1000));
        if (android.os.Build.VERSION.SDK_INT >= 31) b.setAutoEnterEnabled(auto);
        return b.build();
    }

    void updatePipParams() {
        if (!supportsPip()) return;
        try { setPictureInPictureParams(buildPipParams(connected && fileManager == null && !inPip)); }
        catch (Exception ignored) {}
    }

    void enterRemotePip() {
        if (!supportsPip()) { toast("此设备不支持小窗模式"); return; }
        if (!connected) { toast("连接桌面后才能使用小窗"); return; }
        if (fileManager != null) { toast("先关闭文件管理再用小窗"); return; }
        try {
            if (controlPanel != null && controlPanel.getVisibility() == View.VISIBLE) hideSidePanel();
            enterPictureInPictureMode(buildPipParams(true));
        } catch (Exception e) { toast("无法进入小窗模式"); }
    }

    @Override public void onUserLeaveHint() {
        super.onUserLeaveHint();
        if (android.os.Build.VERSION.SDK_INT < 31 && connected && fileManager == null && !inPip) enterRemotePip();
    }

    @Override public void onPictureInPictureModeChanged(boolean isIn, android.content.res.Configuration cfg) {
        super.onPictureInPictureModeChanged(isIn, cfg);
        inPip = isIn;
        if (isIn) {
            if (controlPanel != null) controlPanel.setVisibility(View.GONE);
            if (toolbar != null) toolbar.setVisibility(View.INVISIBLE);
            if (netBar != null) netBar.setVisibility(View.GONE);
            if (bottomBar != null) bottomBar.setVisibility(View.GONE);
            if (pcKeyboard != null) pcKeyboard.setVisibility(View.GONE);
            if (keyBar != null) keyBar.setVisibility(View.GONE);
            if (keyScroll != null) keyScroll.setVisibility(View.GONE);
            if (connLabel != null) connLabel.setVisibility(View.GONE);
        } else {
            updatePipParams();
            if (connected && toolbar != null) {
                toolbar.setVisibility(View.VISIBLE);
                if (netBar != null) netBar.setVisibility(showNetBar ? View.VISIBLE : View.GONE);
            }
        }
    }

    boolean hasDialogOverlay() {
        if (root == null) return false;
        for (int i = 0; i < root.getChildCount(); i++) {
            Object tag = root.getChildAt(i).getTag();
            if ("dialogOverlay".equals(tag)) return true;
        }
        return false;
    }

    boolean remoteInputReady() {
        return connected && token != null && loginSocket != null && !recovery.pending()
                && panel != null && panel.getVisibility() != View.VISIBLE
                && controlPanel != null && controlPanel.getVisibility() != View.VISIBLE
                && pcKeyboard != null && pcKeyboard.getVisibility() != View.VISIBLE
                && fileManager == null && !hasDialogOverlay() && touch != null;
    }

    void releaseRemoteKeys() {
        if (remoteKeys.isEmpty()) return;
        for (Integer vk : new java.util.ArrayList<>(remoteKeys)) sendInput("k " + vk + " u");
        remoteKeys.clear();
    }

    void releaseMouseButtons() {
        for (int i = 0; i < 3; i++) {
            if (remoteMouse[i]) { sendInput("b " + i + " u"); remoteMouse[i] = false; }
        }
    }

    void releaseRemoteInput() {
        releaseRemoteKeys();
        releaseMouseButtons();
        releaseGamepad();
    }

    void sendGamepad() {
        int b = gamepadButtons | gamepadHat;
        int lt = Math.round(Math.max(0f, Math.min(1f, Math.max(padLt, padLtKey > 0 ? 1f : 0f))) * 255);
        int rt = Math.round(Math.max(0f, Math.min(1f, Math.max(padRt, padRtKey > 0 ? 1f : 0f))) * 255);
        int lx = Math.round(Math.max(-1f, Math.min(1f, padLx)) * 32767);
        int ly = Math.round(Math.max(-1f, Math.min(1f, -padLy)) * 32767);
        int rx = Math.round(Math.max(-1f, Math.min(1f, padRx)) * 32767);
        int ry = Math.round(Math.max(-1f, Math.min(1f, -padRy)) * 32767);
        gamepadSeen = true;
        sendInput("g " + b + " " + lt + " " + rt + " " + lx + " " + ly + " " + rx + " " + ry);
    }

    void releaseGamepad() {
        if (!gamepadSeen) return;
        sendInput("g 0 0 0 0 0 0 0");
        gamepadButtons = gamepadHat = padLtKey = padRtKey = 0;
        padLx = padLy = padRx = padRy = padLt = padRt = 0;
        gamepadSeen = false;
    }

    float padAxis(MotionEvent e, int axis) {
        float v = e.getAxisValue(axis);
        if (Float.isNaN(v)) return 0f;
        return Math.max(-1f, Math.min(1f, v));
    }

    float padTrigger(MotionEvent e, int axis, int fallbackAxis) {
        float v = e.getAxisValue(axis);
        if (Float.isNaN(v) || (v == 0f && fallbackAxis >= 0)) v = e.getAxisValue(fallbackAxis);
        if (Float.isNaN(v) || v <= 0f) return 0f;
        if (v > 1f) v /= 255f;
        return Math.max(0f, Math.min(1f, v));
    }

    boolean handleGamepadKey(KeyEvent e) {
        int bit = ExternalInput.gamepadButton(e.getKeyCode());
        int kc = e.getKeyCode();
        boolean trigger = kc == KeyEvent.KEYCODE_BUTTON_L2 || kc == KeyEvent.KEYCODE_BUTTON_R2;
        if (bit == 0 && !trigger) return false;
        if (e.getAction() == KeyEvent.ACTION_DOWN) {
            if (bit != 0) gamepadButtons |= bit;
            if (kc == KeyEvent.KEYCODE_BUTTON_L2) padLtKey = 1;
            if (kc == KeyEvent.KEYCODE_BUTTON_R2) padRtKey = 1;
        } else if (e.getAction() == KeyEvent.ACTION_UP) {
            if (bit != 0) gamepadButtons &= ~bit;
            if (kc == KeyEvent.KEYCODE_BUTTON_L2) padLtKey = 0;
            if (kc == KeyEvent.KEYCODE_BUTTON_R2) padRtKey = 0;
        }
        sendGamepad();
        return true;
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        if (!remoteInputReady()) {
            releaseRemoteKeys();
            releaseMouseButtons();
            releaseGamepad();
            return super.dispatchKeyEvent(e);
        }
        if ((e.isFromSource(InputDevice.SOURCE_GAMEPAD) || e.isFromSource(InputDevice.SOURCE_JOYSTICK))
                && handleGamepadKey(e)) return true;
        int vk = ExternalInput.keyToVk(e);
        if (vk > 0) {
            int action = e.getAction();
            if (action == KeyEvent.ACTION_DOWN) {
                if (e.getRepeatCount() == 0) {
                    remoteKeys.add(vk);
                    sendInput("k " + vk + " d");
                }
            } else if (action == KeyEvent.ACTION_UP) {
                if (remoteKeys.remove(vk)) sendInput("k " + vk + " u");
            }
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    boolean handleMouseTouch(MotionEvent e) {
        int[] n = touch.norm(e.getX() + touch.getLeft(), e.getY() + touch.getTop());
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_MOVE || action == MotionEvent.ACTION_UP)
            sendInput("p " + n[0] + " " + n[1]);
        int state = e.getButtonState();
        for (int btn = 0; btn < 3; btn++) {
            boolean down = (state & (1 << btn)) != 0;
            if (down && !remoteMouse[btn]) {
                sendInput("b " + btn + " d");
                remoteMouse[btn] = true;
            } else if (!down && remoteMouse[btn]) {
                sendInput("b " + btn + " u");
                remoteMouse[btn] = false;
            }
        }
        return true;
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {
        if (e.isFromSource(InputDevice.SOURCE_MOUSE) && remoteInputReady()) {
            if (handleMouseTouch(e)) return true;
        }
        return super.dispatchTouchEvent(e);
    }

    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent e) {
        if (remoteInputReady() && (e.isFromSource(InputDevice.SOURCE_GAMEPAD) || e.isFromSource(InputDevice.SOURCE_JOYSTICK))) {
            if (e.getActionMasked() == MotionEvent.ACTION_MOVE) {
                padLx = padAxis(e, MotionEvent.AXIS_X); padLy = padAxis(e, MotionEvent.AXIS_Y);
                padRx = padAxis(e, MotionEvent.AXIS_Z); padRy = padAxis(e, MotionEvent.AXIS_RZ);
                padLt = padTrigger(e, MotionEvent.AXIS_LTRIGGER, MotionEvent.AXIS_GAS);
                padRt = padTrigger(e, MotionEvent.AXIS_RTRIGGER, MotionEvent.AXIS_BRAKE);
                float hx = padAxis(e, MotionEvent.AXIS_HAT_X), hy = padAxis(e, MotionEvent.AXIS_HAT_Y);
                gamepadHat = 0;
                if (hx < -0.5f) gamepadHat |= 0x0004; else if (hx > 0.5f) gamepadHat |= 0x0008;
                if (hy < -0.5f) gamepadHat |= 0x0001; else if (hy > 0.5f) gamepadHat |= 0x0002;
                sendGamepad();
            }
            return true;
        }
        if (remoteInputReady() && e.isFromSource(InputDevice.SOURCE_MOUSE)) {
            int action = e.getActionMasked();
            if (action == MotionEvent.ACTION_HOVER_MOVE) {
                int[] n = touch.norm(e.getX() + touch.getLeft(), e.getY() + touch.getTop());
                sendInput("p " + n[0] + " " + n[1]);
            }
            float v = e.getAxisValue(MotionEvent.AXIS_VSCROLL);
            int steps = Math.round(v);
            if (steps != 0) sendInput("w " + steps);
            return true;
        }
        return super.dispatchGenericMotionEvent(e);
    }

    void saveWakeInfo(String code, JSONObject resp) {
        try {
            String mac = resp.optString("wake_mac", ""), tok = resp.optString("wake_token", "");
            if (!mac.matches("[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}") || !tok.matches("[0-9a-f]{64}")) return;
            JSONObject item = findHistory(code);
            if (item == null) return;
            item.put("wake_mac", mac.toUpperCase().replace('-', ':'));
            item.put("wake_tok_enc", encryptLocal(tok));
            item.put("updated_at", System.currentTimeMillis());
            saveHistory();
            if (prefs.contains("account_token")) syncAccountInBackground();
        } catch (Exception ignored) {}
    }

    void wakeDevice(final JSONObject item) {
        final String code = item.optString("code");
        final String mac = item.optString("wake_mac", "");
        if (!mac.matches("[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}")) {
            toast("先连接一次这台设备，记录网卡地址后才能唤醒");
            return;
        }
        final String tok = decryptLocal(item.optString("wake_tok_enc", ""));
        show("正在发送唤醒包…");
        new Thread(() -> {
            int direct = WakeSupport.sendDirect(this, mac);
            boolean remote = false;
            String err = "";
            if (!tok.isEmpty()) {
                try { remote = WakeSupport.wakeViaDirectory(code, tok); }
                catch (Exception e) { err = e.getMessage() == null ? "" : e.getMessage(); }
            }
            final boolean ok = direct > 0 || remote;
            final String errMsg = err;
            ui.post(() -> {
                if (ok) {
                    show("已发送唤醒包，等待电脑上线…");
                    ui.postDelayed(this::refreshHistory, 5000);
                } else {
                    show("唤醒失败：" + (errMsg.isEmpty() ? "手机不在同一局域网，且服务器代发不可用" : errMsg));
                }
            });
        }, "wake").start();
    }

    void disconnect(String message) {
        stopPrivacy(); lockOn = false;
        releaseRemoteInput();
        ++sessionEpoch; connected=false; recovery.cancel(); ui.removeCallbacks(deadlineCheck);
        stopClipboard();
        stopAudio();
        dropLinks(); displayRate(0); token=null; activeHost=null; activeCode=null; relaySinceMs=0; lastUdpRetryMs=0; udpRecoverTries=0;
        ui.post(() -> {
            setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
            resetQuality(); switchingStream = false;
            displayList = new JSONArray(); currentDisplayOutput = -1; updateDisplaySection();
            panel.setVisibility(View.VISIBLE); toolbar.setVisibility(View.GONE);
            controlPanel.setVisibility(View.GONE); controlPanel.setTranslationX(0); controlPanel.setAlpha(1f); if (panelScrim != null) panelScrim.setVisibility(View.GONE); bottomBar.setVisibility(View.GONE); pcKeyboard.setVisibility(View.GONE); clearPcMods();
            keyBar.setVisibility(View.GONE); keyScroll.setVisibility(View.GONE);
            connLabel.setVisibility(View.GONE); netBar.setVisibility(View.GONE);
            toolbarTucked = false; toolbar.setAlpha(1f);
            refreshHistory(); updateAccountLabel(); refreshPresenceNow(); updatePrivacyToggle(); updateLockOnToggle(); updatePipParams();
            if (message != null && !message.isEmpty() && status != null) status.setText(message);
            videoW = videoH = 0; surface.setVideoSize(0, 0); resetViewZoom();
            root.setBackgroundColor(C_BG);
            applySystemBars();
            if (pendingTheme && !isFinishing()) { pendingTheme = false; ui.post(this::recreate); }
        });
    }
    void closeQuietly(Closeable c) { try { if (c != null) c.close(); } catch (Exception ignored) {} }
    void sendInput(String line) {
        InputPipe inputQueue=inputPipe;
        if (inputQueue==null || inputSocket==null || !connected || recovery.pending()) return;
        boolean anyLock = pcShiftLock || pcCtrlLock || pcAltLock || pcWinLock;
        if (anyLock && line.length() > 1 && line.charAt(1) == ' ' &&
                (line.charAt(0) == 'p' || line.charAt(0) == 'b' || line.charAt(0) == 'w')) {
            if (pcCtrlLock) inputQueue.add("k 17 d");
            if (pcAltLock) inputQueue.add("k 18 d");
            if (pcShiftLock) inputQueue.add("k 16 d");
            if (pcWinLock) inputQueue.add("k 91 d");
            inputQueue.add(line);
            if (pcWinLock) inputQueue.add("k 91 u");
            if (pcShiftLock) inputQueue.add("k 16 u");
            if (pcAltLock) inputQueue.add("k 18 u");
            if (pcCtrlLock) inputQueue.add("k 17 u");
            return;
        }
        inputQueue.add(line);
    }
    static void writeLine(OutputStream out, String s) throws Exception { out.write((s + "\n").getBytes(StandardCharsets.UTF_8)); out.flush(); }
    static String readLine(InputStream in) throws Exception {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        while (true) {
            int c = in.read();
            if (c < 0 || c == '\n') break;
            if (c != '\r') b.write(c);
            if (b.size() > 8192) break;
        }
        return new String(b.toByteArray(), StandardCharsets.UTF_8);
    }

    static SSLSocket secureChannel(String host, String hello, int timeout) throws Exception {
        SSLContext ctx = SSLContext.getInstance("TLS");
        X509TrustManager tm = new X509TrustManager() {
            public void checkClientTrusted(X509Certificate[] c, String t) {}
            public void checkServerTrusted(X509Certificate[] c, String t) throws CertificateException {
                if (c == null || c.length == 0) throw new CertificateException("no cert");
                try {
                    byte[] d = MessageDigest.getInstance("SHA-256").digest(c[0].getEncoded());
                    StringBuilder sb = new StringBuilder();
                    for (byte x : d) sb.append(String.format("%02x", x));
                    if (srvGatewayFp == null || srvGatewayFp.isEmpty() || !srvGatewayFp.equals(sb.toString())) throw new CertificateException("untrusted host");
                } catch (CertificateException e) { throw e; }
                catch (Exception e) { throw new CertificateException(e); }
            }
            public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        };
        ctx.init(null, new TrustManager[]{tm}, new SecureRandom());
        java.net.Socket raw = new java.net.Socket();
        try {
            if(hello!=null && (srvRelayHost==null || srvRelayHost.isEmpty())) throw new java.io.IOException("未配置服务器中继");
            raw.connect(new java.net.InetSocketAddress(host,hello==null?9460:srvRelayPort),timeout);
            raw.setSoTimeout(timeout);raw.setTcpNoDelay(true);
            if(hello!=null){
                writeLine(raw.getOutputStream(),hello);
                if(!"OK".equals(readLine(raw.getInputStream())))throw new java.io.IOException("中继不可达");
            }
            SSLSocket s=(SSLSocket)ctx.getSocketFactory().createSocket(raw,host,9460,true);
            s.setSoTimeout(hello==null?1600:7000);s.startHandshake();s.setSoTimeout(0);return s;
        } catch(Exception ex){raw.close();throw ex;}
    }

    SecretKey localKey() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (!ks.containsAlias(KEY_ALIAS)) {
            KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            kg.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build());
            kg.generateKey();
        }
        return ((KeyStore.SecretKeyEntry) ks.getEntry(KEY_ALIAS, null)).getSecretKey();
    }
    String encryptLocal(String plain) {
        try {
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.ENCRYPT_MODE, localKey());
            byte[] iv = c.getIV(), ct = c.doFinal(plain.getBytes(StandardCharsets.UTF_8));
            byte[] all = new byte[iv.length + ct.length];
            System.arraycopy(iv, 0, all, 0, iv.length); System.arraycopy(ct, 0, all, iv.length, ct.length);
            return Base64.encodeToString(all, Base64.NO_WRAP);
        } catch (Exception e) { return ""; }
    }
    String decryptLocal(String enc) {
        try {
            byte[] all = Base64.decode(enc, Base64.NO_WRAP);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, localKey(), new GCMParameterSpec(128, all, 0, 12));
            return new String(c.doFinal(all, 12, all.length - 12), StandardCharsets.UTF_8);
        } catch (Exception e) { return ""; }
    }

    void loadHistory() {
        try { history = new JSONArray(prefs.getString("history", "[]")); } catch (Exception e) { history = new JSONArray(); }
        refreshHistory(); updateAccountLabel();
    }
    void saveHistory() { prefs.edit().putString("history", history.toString()).apply(); }
    JSONObject findHistory(String code) {
        for (int i = 0; i < history.length(); i++) {
            JSONObject o = history.optJSONObject(i);
            if (o != null && code.equals(o.optString("code"))) return o;
        }
        return null;
    }
    void recordSuccess(String code, String name, String pwd, String host, String port, boolean request) {
        try {
            JSONObject item = findHistory(code);
            long now = System.currentTimeMillis();
            if (item == null) { item = new JSONObject(); item.put("count", 0); history.put(item); }
            item.put("code", code); item.put("name", name); item.put("host", host); item.put("port", port);
            item.put("last", now); item.put("updated_at", now);
            item.put("count", item.optInt("count", 0) + 1);
            item.put("pwd_enc", pwd.isEmpty() ? "" : encryptLocal(pwd));
            item.put("request", request);
            saveHistory();
            if (prefs.contains("account_token")) syncAccountInBackground();
        } catch (Exception ignored) {}
    }

    String accountErr(String m) {
        if (m == null) return "网络错误";
        String x = m.toLowerCase(java.util.Locale.ROOT);
        if (x.contains("invalid") || x.contains("no_such") || x.contains("credential") || x.contains("password")) return "用户名或密码不对";
        if (x.contains("exist") || x.contains("taken") || x.contains("duplicate")) return "账号已存在，请直接点登录";
        return m;
    }
    boolean accountLoggedIn() {
        return prefs.contains("account_token") && !prefs.getString("account_user", "").isEmpty();
    }
    void showAccountDialog() {
        if (prefs.getString("server_url", "").isEmpty()) {
            toast("账号同步只在配置自定义服务器后可用，用于在手机和电脑间同步连接历史和密码；局域网直连不需要账号");
            return;
        }
        FrameLayout ov = dialogOverlay();
        LinearLayout card = dialogCard(ov);
        if (accountLoggedIn()) fillAccountLoggedDialog(ov, card);
        else fillAccountDialog(ov, card, 0);
    }
    void fillAccountLoggedDialog(final FrameLayout ov, final LinearLayout card) {
        card.removeAllViews();
        TextView title = new TextView(this);
        title.setText("账号同步"); title.setTextSize(18);
        title.setTypeface(Typeface.DEFAULT_BOLD); title.setTextColor(C_DARK);
        card.addView(title);
        TextView who = new TextView(this);
        who.setText("已登录：" + prefs.getString("account_user", "")); who.setTextSize(14);
        who.setTypeface(Typeface.DEFAULT_BOLD); who.setTextColor(C_TEXT);
        who.setPadding(0, dp(14), 0, dp(4)); card.addView(who);
        TextView tip = new TextView(this);
        tip.setText("连接历史和保存的密码会在登录同一账号的手机和电脑之间同步（需要自定义服务器）。"); tip.setTextColor(C_MUTED); tip.setTextSize(11);
        tip.setPadding(0, dp(4), 0, dp(14)); card.addView(tip);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        card.addView(row);
        final TextView sync = dialogButton("立即同步", C_ACCENT, Color.WHITE);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(0, dp(44), 1); sp.setMargins(0, 0, dp(8), 0);
        sync.setLayoutParams(sp);
        sync.setOnClickListener(v -> {
            root.removeView(ov);
            show("正在同步连接历史…");
            syncAccountInBackground();
        });
        row.addView(sync);
        TextView logout = dialogButton("退出登录", C_CHIP, C_DARK);
        logout.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        logout.setOnClickListener(v -> {
            prefs.edit().remove("account_token").remove("account_user").remove("account_pwd_enc").apply();
            root.removeView(ov);
            updateAccountLabel();
            show("已退出账号");
            toast("已退出登录");
        });
        row.addView(logout);
        TextView close = dialogButton("关闭", C_CHIP, C_DARK);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(-1, dp(44)); cp.setMargins(0, dp(10), 0, 0);
        close.setLayoutParams(cp);
        close.setOnClickListener(v -> root.removeView(ov));
        card.addView(close);
    }
    void fillAccountDialog(final FrameLayout ov, final LinearLayout card, final int mode) {
        boolean register = mode == 1, reset = mode == 2;
        card.removeAllViews();
        LinearLayout top = new LinearLayout(this); top.setOrientation(LinearLayout.HORIZONTAL); top.setGravity(Gravity.CENTER_VERTICAL);
        TextView title = new TextView(this);
        title.setText(mode == 1 ? "注册账号" : (mode == 2 ? "重置密码" : "账号同步")); title.setTextSize(18);
        title.setTypeface(Typeface.DEFAULT_BOLD); title.setTextColor(C_DARK);
        top.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        TextView side = new TextView(this);
        side.setText(mode == 0 ? "注册" : "返回登录"); side.setTextColor(C_ACCENT); side.setTextSize(12);
        side.setGravity(Gravity.CENTER); side.setBackground(bg(C_ACCENT_SOFT, 12)); side.setPadding(dp(10), dp(6), dp(10), dp(6));
        side.setOnClickListener(v -> fillAccountDialog(ov, card, mode == 0 ? 1 : 0));
        top.addView(side);
        card.addView(top);
        TextView tip = new TextView(this);
        tip.setText(mode == 1 ? "填写用户名、邮箱和密码完成注册；邮箱用于以后找回密码。"
                : (mode == 2 ? "输入用户名和注册邮箱，设置新密码；验证通过后会自动登录。"
                : "登录同一账号可在手机和电脑间同步连接历史和保存的密码（需要配置自定义服务器）。不登录也能直接连接。"));
        tip.setTextColor(C_MUTED); tip.setTextSize(11); tip.setPadding(0, dp(6), 0, dp(10));
        card.addView(tip);
        card.addView(dialogLabel("用户名"));
        final EditText user = dialogInput("用户名", prefs.getString("account_user", ""), false, false);
        card.addView(user, new LinearLayout.LayoutParams(-1, -2));
        final EditText email;
        if (register || reset) {
            card.addView(dialogLabel("邮箱"));
            email = dialogInput("name@example.com", "", false, false);
            card.addView(email, new LinearLayout.LayoutParams(-1, -2));
        } else email = null;
        card.addView(dialogLabel(reset ? "新密码" : (register ? "密码" : "账号密码")));
        final EditText pass = dialogInput("至少 8 位", "", true, false);
        card.addView(pass, new LinearLayout.LayoutParams(-1, -2));
        final EditText confirm;
        if (register || reset) {
            card.addView(dialogLabel("确认密码"));
            confirm = dialogInput("再输入一次密码", "", true, false);
            card.addView(confirm, new LinearLayout.LayoutParams(-1, -2));
        } else confirm = null;
        if (mode == 0) {
            TextView forgot = new TextView(this);
            forgot.setText("忘记密码？"); forgot.setTextColor(C_ACCENT); forgot.setTextSize(12);
            forgot.setPadding(dp(2), dp(10), 0, 0); forgot.setGravity(Gravity.END);
            forgot.setOnClickListener(v -> fillAccountDialog(ov, card, 2));
            card.addView(forgot, new LinearLayout.LayoutParams(-1, -2));
        }
        final TextView err = new TextView(this); err.setTextColor(C_ERROR); err.setTextSize(11);
        err.setPadding(dp(2), dp(8), 0, dp(2)); err.setMinHeight(dp(24)); card.addView(err);
        LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, -2); rp.setMargins(0, dp(6), 0, 0);
        card.addView(row, rp);
        TextView primary = dialogButton(mode == 1 ? "注册" : (mode == 2 ? "重置密码" : "登录"), C_ACCENT, Color.WHITE);
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, dp(44), 1); lp1.setMargins(0, 0, dp(8), 0);
        primary.setLayoutParams(lp1);
        primary.setOnClickListener(v -> {
            String u = user.getText().toString().trim(), p = pass.getText().toString();
            if (mode == 0) { accountAction(u, p, "", false, err, ov); return; }
            String em = email.getText().toString().trim();
            if (!u.matches("[A-Za-z0-9_.@+-]{3,64}")) { err.setTextColor(C_ERROR); err.setText("用户名需为 3-64 位字母、数字或 . _ @ + -"); return; }
            if (!em.matches("[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}")) { err.setTextColor(C_ERROR); err.setText("请输入有效的邮箱地址"); return; }
            if (p.length() < 8) { err.setTextColor(C_ERROR); err.setText("密码至少 8 位"); return; }
            if (!p.equals(confirm.getText().toString())) { err.setTextColor(C_ERROR); err.setText("两次输入的密码不一致"); return; }
            if (mode == 1) accountAction(u, p, em, true, err, ov);
            else accountResetAction(u, em, p, err, ov);
        });
        row.addView(primary);
        TextView cancel = dialogButton("取消", C_CHIP, C_DARK);
        cancel.setLayoutParams(new LinearLayout.LayoutParams(0, dp(44), 1));
        cancel.setOnClickListener(v -> root.removeView(ov)); row.addView(cancel);
    }
    void accountResetAction(final String user, final String email, final String password, final TextView err, final View ov) {
        err.setTextColor(C_SUB); err.setText("重置中…");
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject().put("username", user).put("email", email).put("new_password", password);
                JSONObject resp = accountRequest("POST", "/reset", body, null);
                prefs.edit().putString("account_user", user).putString("account_token", resp.getString("token"))
                        .putString("account_pwd_enc", encryptLocal(password)).apply();
                ui.post(() -> {
                    root.removeView(ov);
                    accountLabel.setText("已登录：" + user + " · 连接历史自动同步");
                    accountBtn.setText(user);
                    show("密码已重置并登录，正在同步历史…");
                    syncAccountInBackground();
                });
            } catch (Exception e) {
                String msg = accountErr(e.getMessage());
                if (msg.contains("用户名或密码不对")) msg = "用户名或邮箱不匹配";
                final String fm = msg;
                ui.post(() -> { err.setTextColor(C_ERROR); err.setText(fm); });
            }
        }, "reset").start();
    }
    void accountAction(final String user, final String password, final String email, final boolean register, final TextView err, final View ov) {
        if (!user.matches("[A-Za-z0-9_.@+-]{3,64}")) { err.setTextColor(C_ERROR); err.setText("用户名需为 3-64 位字母、数字或 . _ @ + -"); return; }
        if (password.length() < 8) { err.setTextColor(C_ERROR); err.setText("账号密码至少 8 位"); return; }
        err.setTextColor(C_SUB); err.setText(register ? "注册中…" : "登录中…");
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject().put("username", user).put("password", password);
                if (register && email != null && !email.isEmpty()) body.put("email", email);
                JSONObject resp = accountRequest("POST", register ? "/register" : "/login", body, null);
                prefs.edit().putString("account_user", user).putString("account_token", resp.getString("token"))
                        .putString("account_pwd_enc", encryptLocal(password)).apply();
                ui.post(() -> {
                    root.removeView(ov);
                    accountLabel.setText("已登录：" + user + " · 连接历史自动同步");
                    accountBtn.setText(user);
                    show("账号已登录，正在同步历史…");
                    syncAccountInBackground();
                });
            } catch (Exception e) {
                final String msg = accountErr(e.getMessage());
                ui.post(() -> { err.setTextColor(C_ERROR); err.setText(msg); });
            }
        }, "account").start();
    }
    void syncAccountInBackground() { new Thread(this::syncAccount, "sync").start(); }
    JSONObject accountRequest(String method, String path, JSONObject body, String tok) throws Exception {
        if (srvAccount == null || srvAccount.isEmpty()) throw new Exception("未配置服务器，无法使用账号功能");
        HttpURLConnection c = openServerConnection(srvAccount + path);
        c.setRequestMethod(method); c.setConnectTimeout(10000); c.setReadTimeout(15000);
        c.setRequestProperty("Content-Type", "application/json");
        if (tok != null) c.setRequestProperty("Authorization", "Bearer " + tok);
        if (body != null) { c.setDoOutput(true); c.getOutputStream().write(body.toString().getBytes(StandardCharsets.UTF_8)); }
        int code = c.getResponseCode();
        InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
        ByteArrayOutputStream out = new ByteArrayOutputStream(); byte[] buf = new byte[8192]; int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        String text = new String(out.toByteArray(), StandardCharsets.UTF_8);
        if (code >= 400) {
            String err = "HTTP " + code;
            try { err = new JSONObject(text).optString("error", err); } catch (Exception ignored) {}
            throw new Exception(err);
        }
        return new JSONObject(text);
    }
    byte[] syncKey(String user, String password) throws Exception {
        PBEKeySpec spec = new PBEKeySpec(password.toCharArray(), ("rtc-account-sync-v1|" + user).getBytes(StandardCharsets.UTF_8), 200000, 256);
        return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
    }
    String encryptSync(byte[] key, String plain) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"));
        byte[] iv = c.getIV(), ct = c.doFinal(plain.getBytes(StandardCharsets.UTF_8));
        byte[] all = new byte[iv.length + ct.length];
        System.arraycopy(iv, 0, all, 0, 12); System.arraycopy(ct, 0, all, 12, ct.length);
        return Base64.encodeToString(all, Base64.NO_WRAP);
    }
    String decryptSync(byte[] key, String blob) {
        try {
            byte[] all = Base64.decode(blob, Base64.NO_WRAP);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, all, 0, 12));
            return new String(c.doFinal(all, 12, all.length - 12), StandardCharsets.UTF_8);
        } catch (Exception e) { return ""; }
    }
    synchronized void syncAccount() {
        String tok = prefs.getString("account_token", ""), user = prefs.getString("account_user", "");
        String pwd = decryptLocal(prefs.getString("account_pwd_enc", ""));
        if (tok.isEmpty() || user.isEmpty() || pwd.isEmpty()) return;
        try {
            byte[] key = syncKey(user, pwd);
            JSONObject get = accountRequest("GET", "/history", null, tok);
            JSONArray remote = get.optJSONArray("items");
            JSONArray push = new JSONArray();
            for (int i = 0; i < history.length(); i++) {
                JSONObject lo = history.optJSONObject(i);
                if (lo == null) continue;
                JSONObject item = new JSONObject();
                item.put("device_code", lo.optString("code"));
                item.put("name", lo.optString("name"));
                item.put("last_connected", lo.optLong("last", 0));
                item.put("connect_count", lo.optInt("count", 0));
                item.put("updated_at", lo.optLong("updated_at", 0));
                String lp = decryptLocal(lo.optString("pwd_enc"));
                item.put("secret_blob", lp.isEmpty() ? "" : encryptSync(key, lp));
                push.put(item);
            }
            if (push.length() > 0) remote = accountRequest("PUT", "/history", new JSONObject().put("items", push), tok).optJSONArray("items");
            if (remote != null) {
                for (int i = 0; i < remote.length(); i++) {
                    JSONObject ro = remote.optJSONObject(i);
                    if (ro == null) continue;
                    String code = ro.optString("device_code");
                    JSONObject lo = findHistory(code);
                    String rp = ro.optString("secret_blob").isEmpty() ? "" : decryptSync(key, ro.optString("secret_blob"));
                    if (lo == null) {
                        lo = new JSONObject(); lo.put("code", code);
                        lo.put("host", prefs.getString("last_host", ""));
                        lo.put("port", prefs.getString("last_port", "9460"));
                        lo.put("pwd_enc", rp.isEmpty() ? "" : encryptLocal(rp));
                        history.put(lo);
                    } else if (decryptLocal(lo.optString("pwd_enc")).isEmpty() && !rp.isEmpty()) lo.put("pwd_enc", encryptLocal(rp));
                    if (ro.optString("name").length() > 0) lo.put("name", ro.optString("name"));
                    lo.put("last", ro.optLong("last_connected", lo.optLong("last", 0)));
                    lo.put("count", ro.optInt("connect_count", lo.optInt("count", 0)));
                    lo.put("updated_at", ro.optLong("updated_at", lo.optLong("updated_at", 0)));
                }
            }
            saveHistory();
            ui.post(() -> { refreshHistory(); show("连接历史已同步"); });
        } catch (Exception e) { show("同步失败：" + (e.getMessage() == null ? "网络错误" : e.getMessage())); }
    }

    static class RefreshIconView extends View {
        int iconColor;
        RefreshIconView(Context c, int iconColor, int bgColor, int borderColor) {
            super(c); this.iconColor = iconColor;
            setClickable(true); setFocusable(true);
        }
        @Override protected void onDraw(android.graphics.Canvas cv) {
            float w = getWidth(), h = getHeight();
            float density = getResources().getDisplayMetrics().density;
            float cx = w / 2f, cy = h / 2f;
            float side = Math.min(w, h) * 0.72f;
            float r = side * 0.30f;
            android.graphics.Paint p = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
            p.setColor(iconColor);
            p.setStyle(android.graphics.Paint.Style.STROKE);
            p.setStrokeWidth(Math.max(2.2f * density, side * 0.12f));
            p.setStrokeCap(android.graphics.Paint.Cap.BUTT);
            android.graphics.RectF oval = new android.graphics.RectF(cx - r, cy - r, cx + r, cy + r);
            cv.drawArc(oval, 200f, 140f, false, p);
            cv.drawArc(oval, 20f, 140f, false, p);
            android.graphics.Paint fill = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
            fill.setColor(iconColor); fill.setStyle(android.graphics.Paint.Style.FILL);
            drawArrow(cv, fill, cx, cy, r, 340f, side);
            drawArrow(cv, fill, cx, cy, r, 160f, side);
        }
        static void drawArrow(android.graphics.Canvas cv, android.graphics.Paint fill, float cx, float cy, float r, float deg, float side) {
            double a = Math.toRadians(deg);
            float px = cx + (float) (r * Math.cos(a)), py = cy + (float) (r * Math.sin(a));
            float tx = (float) -Math.sin(a), ty = (float) Math.cos(a);
            float nx = -ty, ny = tx;
            float L = side * 0.20f, half = side * 0.135f;
            float bx = px - tx * L * 0.30f, by = py - ty * L * 0.30f;
            float tipX = px + tx * L * 0.70f, tipY = py + ty * L * 0.70f;
            android.graphics.Path path = new android.graphics.Path();
            path.moveTo(bx + nx * half, by + ny * half);
            path.lineTo(tipX, tipY);
            path.lineTo(bx - nx * half, by - ny * half);
            path.close();
            cv.drawPath(path, fill);
        }
    }

    static class PcIconView extends View {
        int color;
        PcIconView(Context c, int color) { super(c); this.color = color; }
        void setColor(int c) { color = c; invalidate(); }
        @Override protected void onDraw(android.graphics.Canvas cv) {
            float w = getWidth(), h = getHeight();
            android.graphics.Paint p = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
            p.setColor(color);
            float m = w * 0.08f, top = h * 0.10f, bottom = h * 0.70f;
            cv.drawRoundRect(new android.graphics.RectF(m, top, w - m, bottom), w * 0.09f, w * 0.09f, p);
            cv.drawRect(w * 0.43f, bottom, w * 0.57f, h * 0.85f, p);
            cv.drawRoundRect(new android.graphics.RectF(w * 0.24f, h * 0.84f, w * 0.76f, h * 0.96f), w * 0.05f, w * 0.05f, p);
        }
    }

    static class AspectSurfaceView extends SurfaceView {
        int vw, vh;
        AspectSurfaceView(Context c) { super(c); }
        void setVideoSize(int w, int h) { if (w == vw && h == vh) return; vw = w; vh = h; requestLayout(); }
        @Override protected void onMeasure(int wSpec, int hSpec) {
            int aw = MeasureSpec.getSize(wSpec), ah = MeasureSpec.getSize(hSpec);
            int w = aw, h = ah;
            if (vw > 0 && vh > 0 && aw > 0 && ah > 0) {
                if ((long) aw * vh > (long) ah * vw) w = (int) ((long) ah * vw / vh);
                else h = (int) ((long) aw * vh / vw);
            }
            setMeasuredDimension(w, h);
        }
    }

    static class TouchView extends View {
        interface Listener {
            void move(int nx, int ny); void relative(int dx, int dy); void button(int btn, boolean down);
            void tap(int nx, int ny); void rightClick(int nx, int ny);
        }
        Listener listener;
        boolean pointerMode;
        int vmx = 5000, vmy = 5000;
        float downX, downY, lastX, lastY, accX, accY;
        boolean dragging, longFired, moved, draggingPointer, pinching, pinchMoved;
        float pinchDist0, pinchZoom0, pinchPanX0, pinchPanY0, pinchFX0, pinchFY0;
        int maxPtr = 1;
        Handler h = new Handler(Looper.getMainLooper());
        Runnable longPress = new Runnable() {
            public void run() {
                if (!dragging && !pinching && !moved && listener != null) {
                    longFired = true;
                    if (pointerMode) {
                        listener.move(vmx, vmy);
                        listener.button(0, true);
                        draggingPointer = true;
                    } else {
                        int[] p = norm(lastX, lastY);
                        listener.rightClick(p[0], p[1]);
                    }
                }
            }
        };
        TouchView(Context c) { super(c); }
        @Override protected void onDraw(android.graphics.Canvas cv) {
            MainActivity a = (MainActivity) getContext();
            if (!pointerMode || a.hostPointer || !a.connected || getWidth() <= 0 || getHeight() <= 0) return;
            float viewW = getWidth(), viewH = getHeight();
            float sc = Math.min(viewW / (a.videoW > 0 ? a.videoW : 16), viewH / (a.videoH > 0 ? a.videoH : 9));
            float dw = (a.videoW > 0 ? a.videoW : 16) * sc, dh = (a.videoH > 0 ? a.videoH : 9) * sc;
            float px = (viewW / 2f + a.viewPanX) + (vmx / 10000f - 0.5f) * dw * a.viewZoom;
            float py = (viewH / 2f + a.viewPanY) + (vmy / 10000f - 0.5f) * dh * a.viewZoom;
            if (!a.cursorVisible) return;
            float d = getResources().getDisplayMetrics().density;
            CursorShape cs = a.cursorShape;
            if (cs != null && cs.bmp != null) {
                float maxDim = Math.max(1f, Math.max(cs.bmp.getWidth(), cs.bmp.getHeight()));
                float sc2 = (13f * d) / maxDim;
                cv.save(); cv.translate(px, py); cv.scale(sc2, sc2);
                if (cs.outline) {
                    android.graphics.Paint sp = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG |
                            android.graphics.Paint.FILTER_BITMAP_FLAG);
                    sp.setColorFilter(new android.graphics.PorterDuffColorFilter(0xFF000000,
                            android.graphics.PorterDuff.Mode.SRC_IN));
                    for (float[] off : new float[][]{{0.7f,0}, {-0.7f,0}, {0,0.7f}, {0,-0.7f}})
                        cv.drawBitmap(cs.bmp, -cs.hx + off[0], -cs.hy + off[1], sp);
                }
                android.graphics.Paint bp = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG |
                        android.graphics.Paint.FILTER_BITMAP_FLAG);
                cv.drawBitmap(cs.bmp, -cs.hx, -cs.hy, bp);
                cv.restore();
                return;
            }
            android.graphics.Path path = new android.graphics.Path();
            path.moveTo(0, 0);
            path.lineTo(0, 15f * d);
            path.lineTo(4.2f * d, 11.8f * d);
            path.lineTo(7f * d, 18.2f * d);
            path.lineTo(10.2f * d, 16.8f * d);
            path.lineTo(7.4f * d, 10.6f * d);
            path.lineTo(12.8f * d, 10.6f * d);
            path.close();
            cv.save(); cv.translate(px, py);
            android.graphics.Paint stroke = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
            stroke.setStyle(android.graphics.Paint.Style.STROKE); stroke.setColor(0xCC000000);
            stroke.setStrokeWidth(2.6f * d); stroke.setStrokeJoin(android.graphics.Paint.Join.ROUND);
            cv.drawPath(path, stroke);
            android.graphics.Paint fill = new android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG);
            fill.setStyle(android.graphics.Paint.Style.FILL); fill.setColor(0xFFFFFFFF);
            cv.drawPath(path, fill);
            cv.restore();
        }
        void pointerDelta(float dx, float dy, float kx, float ky) {
            accX += dx * kx * 1.5f;
            accY += dy * ky * 1.5f;
            int ix = (int) accX, iy = (int) accY;
            if (ix != 0 || iy != 0) {
                accX -= ix; accY -= iy;
                vmx = Math.max(0, Math.min(10000, vmx + ix));
                vmy = Math.max(0, Math.min(10000, vmy + iy));
                if (listener != null) listener.move(vmx, vmy);
                invalidate();
            }
        }
        void setListener(Listener l) { listener = l; }
        int[] norm(float x, float y) {
            MainActivity a = (MainActivity) getContext();
            int vw = a.videoW > 0 ? a.videoW : 16, vh = a.videoH > 0 ? a.videoH : 9;
            float viewW = getWidth(), viewH = getHeight();
            float sc = Math.min(viewW / vw, viewH / vh);
            float dw = vw * sc, dh = vh * sc;
            float nx = (x - (viewW / 2f + a.viewPanX)) / (dw * a.viewZoom) + 0.5f;
            float ny = (y - (viewH / 2f + a.viewPanY)) / (dh * a.viewZoom) + 0.5f;
            nx = Math.max(0, Math.min(1, nx)); ny = Math.max(0, Math.min(1, ny));
            return new int[]{Math.round(nx * 10000), Math.round(ny * 10000)};
        }
        void startPinch(MotionEvent e) {
            float x0 = e.getX(0), y0 = e.getY(0), x1 = e.getX(1), y1 = e.getY(1);
            pinchDist0 = Math.max(1f, (float) Math.hypot(x1 - x0, y1 - y0));
            pinchFX0 = (x0 + x1) / 2f; pinchFY0 = (y0 + y1) / 2f;
            MainActivity a = (MainActivity) getContext();
            pinchZoom0 = a.viewZoom; pinchPanX0 = a.viewPanX; pinchPanY0 = a.viewPanY;
            pinchMoved = false;
        }
        void handlePinch(MotionEvent e) {
            MainActivity a = (MainActivity) getContext();
            float x0 = e.getX(0), y0 = e.getY(0), x1 = e.getX(1), y1 = e.getY(1);
            float dist = (float) Math.hypot(x1 - x0, y1 - y0);
            float fx = (x0 + x1) / 2f, fy = (y0 + y1) / 2f;
            float nz = Math.max(1f, Math.min(4f, pinchZoom0 * dist / pinchDist0));
            float viewW = Math.max(1, getWidth()), viewH = Math.max(1, getHeight());
            float baseW = a.surface != null && a.surface.getWidth() > 0 ? a.surface.getWidth() : viewW;
            float baseH = a.surface != null && a.surface.getHeight() > 0 ? a.surface.getHeight() : viewH;
            float qx = (pinchFX0 - (viewW / 2f + pinchPanX0)) / (baseW * pinchZoom0);
            float qy = (pinchFY0 - (viewH / 2f + pinchPanY0)) / (baseH * pinchZoom0);
            float px = fx - viewW / 2f - qx * baseW * nz;
            float py = fy - viewH / 2f - qy * baseH * nz;
            float maxX = Math.max(0f, (baseW * nz - viewW) / 2f);
            float maxY = Math.max(0f, (baseH * nz - viewH) / 2f);
            px = Math.max(-maxX, Math.min(maxX, px));
            py = Math.max(-maxY, Math.min(maxY, py));
            if (nz <= 1.001f) { nz = 1f; px = 0f; py = 0f; }
            if (Math.abs(nz - pinchZoom0) > 0.02f || Math.hypot(fx - pinchFX0, fy - pinchFY0) > 12f) pinchMoved = true;
            a.viewZoom = nz; a.viewPanX = px; a.viewPanY = py;
            a.applyViewTransform();
        }
        @Override public boolean onTouchEvent(MotionEvent e) {
            MainActivity a = (MainActivity) getContext();
            if (!a.connected || a.recovery.pending()) return false;
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = lastX = e.getX(); downY = lastY = e.getY(); accX = accY = 0;
                    dragging = false; longFired = false; moved = false; draggingPointer = false;
                    pinching = false; pinchMoved = false; maxPtr = 1;
                    h.postDelayed(longPress, 550);
                    if (!pointerMode) { int[] p = norm(downX, downY); if (listener != null) listener.move(p[0], p[1]); }
                    return true;
                case MotionEvent.ACTION_POINTER_DOWN:
                    maxPtr = Math.max(maxPtr, e.getPointerCount());
                    h.removeCallbacks(longPress);
                    if (draggingPointer && listener != null) { listener.button(0, false); draggingPointer = false; longFired = true; }
                    if (dragging && listener != null) { listener.button(0, false); dragging = false; }
                    if (e.getPointerCount() >= 2) { startPinch(e); pinching = true; }
                    return true;
                case MotionEvent.ACTION_MOVE: {
                    float x = e.getX(), y = e.getY();
                    if (e.getPointerCount() >= 2) {
                        if (!pinching) { startPinch(e); pinching = true; }
                        handlePinch(e);
                        if (pinchMoved) moved = true;
                        lastX = x; lastY = y;
                        return true;
                    }
                    if (!moved && Math.hypot(x - downX, y - downY) > 12) { moved = true; h.removeCallbacks(longPress); }
                    if (!pointerMode && dragging && listener != null) {
                        for (int hi = 0; hi < e.getHistorySize(); hi++) {
                            int[] hm = norm(e.getHistoricalX(0, hi), e.getHistoricalY(0, hi));
                            listener.move(hm[0], hm[1]);
                        }
                    }
                    if (pointerMode) {
                        if (!pinching && listener != null) {
                            int vw = a.videoW > 0 ? a.videoW : 16, vh = a.videoH > 0 ? a.videoH : 9;
                            float kx = 10000f / Math.max(1, getWidth()) / Math.max(0.2f, a.viewZoom);
                            float ky = kx * ((float) vw / Math.max(1, vh));
                            for (int hi = 0; hi < e.getHistorySize(); hi++) {
                                float hx = e.getHistoricalX(0, hi), hy = e.getHistoricalY(0, hi);
                                pointerDelta(hx - lastX, hy - lastY, kx, ky);
                                lastX = hx; lastY = hy;
                            }
                            pointerDelta(x - lastX, y - lastY, kx, ky);
                        }
                    } else {
                        if (!dragging && moved && !longFired) { dragging = true; if (listener != null) listener.button(0, true); }
                        if (dragging) { int[] m = norm(x, y); if (listener != null) listener.move(m[0], m[1]); }
                    }
                    lastX = x; lastY = y;
                    return true;
                }
                case MotionEvent.ACTION_POINTER_UP:
                    maxPtr = Math.max(maxPtr, e.getPointerCount());
                    pinching = false;
                    lastX = e.getX(0); lastY = e.getY(0);
                    return true;
                case MotionEvent.ACTION_UP:
                    h.removeCallbacks(longPress);
                    if (draggingPointer) {
                        if (listener != null) listener.button(0, false);
                        draggingPointer = false; pinching = false;
                        return true;
                    }
                    pinching = false;
                    if (pointerMode) {
                        if (!moved && !longFired && listener != null) {
                            if (maxPtr >= 2) listener.rightClick(vmx, vmy);
                            else listener.tap(vmx, vmy);
                        }
                    }
                    else if (dragging) { if (listener != null) listener.button(0, false); dragging = false; }
                    else if (!longFired && maxPtr < 2) { int[] u = norm(e.getX(), e.getY()); if (listener != null) listener.tap(u[0], u[1]); }
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    h.removeCallbacks(longPress);
                    if (draggingPointer && listener != null) { listener.button(0, false); draggingPointer = false; }
                    if (dragging && listener != null) { listener.button(0, false); dragging = false; }
                    pinching = false;
                    return true;
            }
            return true;
        }
    }

    void applyViewTransform() {
        if (surface == null) return;
        surface.setPivotX(surface.getWidth() / 2f);
        surface.setPivotY(surface.getHeight() / 2f);
        surface.setScaleX(viewZoom); surface.setScaleY(viewZoom);
        surface.setTranslationX(viewPanX); surface.setTranslationY(viewPanY);
        if (touch != null) touch.invalidate();
    }
    void resetViewZoom() {
        viewZoom = 1f; viewPanX = 0f; viewPanY = 0f;
        applyViewTransform();
    }
    boolean panelOnLeft() { return toolbarTucked && dockLeft; }
    void positionPanelSide() {
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) controlPanel.getLayoutParams();
        int g = Gravity.TOP | (panelOnLeft() ? Gravity.START : Gravity.END);
        if (lp.gravity != g) { lp.gravity = g; controlPanel.setLayoutParams(lp); }
    }
    void showSidePanel() {
        positionPanelSide();
        qualityNavigate(0);
        if (displayList.length() == 0) loadDisplays();
        if (panelScrim != null) { panelScrim.setVisibility(View.VISIBLE); panelScrim.bringToFront(); }
        controlPanel.setVisibility(View.VISIBLE);
        controlPanel.bringToFront();
        boolean left = panelOnLeft();
        float from = (controlPanel.getWidth() > 0 ? controlPanel.getWidth() + dp(10) : dp(260)) * (left ? -1 : 1);
        controlPanel.setTranslationX(from); controlPanel.setAlpha(0.6f);
        controlPanel.animate().translationX(0).alpha(1f).setDuration(180).start();
    }
    void hideSidePanel() {
        if (controlPanel == null || controlPanel.getVisibility() != View.VISIBLE) return;
        boolean left = panelOnLeft();
        float to = (controlPanel.getWidth() > 0 ? controlPanel.getWidth() + dp(10) : dp(260)) * (left ? -1 : 1);
        controlPanel.animate().translationX(to).alpha(0.6f).setDuration(140)
            .withEndAction(() -> { controlPanel.setVisibility(View.GONE); controlPanel.setAlpha(1f); controlPanel.setTranslationX(0); if (panelScrim != null) panelScrim.setVisibility(View.GONE); }).start();
    }
    void placeToolbar() {
        int rw = root.getWidth(), rh = root.getHeight();
        if (rw == 0 || rh == 0 || toolbar == null) return;
        int tw = toolbar.getWidth(), th = toolbar.getHeight();
        float x = rw - tw - dp(6);
        float y = (rh - th) / 2f;
        toolbar.setX(Math.max(0, Math.min(rw - tw, x)));
        toolbar.setY(Math.max(dp(44), Math.min(rh - th - dp(44), y)));
    }
    void clampToolbar() {
        int rw = root.getWidth(), rh = root.getHeight();
        float x = Math.max(0, Math.min(rw - toolbar.getWidth(), toolbar.getX()));
        float y = Math.max(dp(44), Math.min(rh - toolbar.getHeight() - dp(44), toolbar.getY()));
        toolbar.setX(x); toolbar.setY(y);
    }
    void dockToolbar(boolean left) {
        toolbarTucked = true; hideSidePanel();
        toolbar.post(() -> {
            int rw = root.getWidth(), rh = root.getHeight();
            float y = Math.max(dp(44), Math.min(rh - toolbar.getHeight() - dp(44), toolbar.getY()));
            float x = left ? -toolbar.getWidth() + dp(22) : rw - dp(22);
            toolbar.animate().x(x).y(y).alpha(0.55f).setDuration(150).start();
        });
    }
    void untuckToolbar() {
        toolbarTucked = false;
        showSidePanel();
        toolbar.post(() -> {
            int rw = root.getWidth(), rh = root.getHeight();
            int tw = toolbar.getWidth(), th = toolbar.getHeight();
            float x = Math.max(0, rw - tw - dp(6));
            float y = Math.max(dp(44), Math.min(rh - th - dp(44), toolbar.getY()));
            toolbar.animate().x(x).y(y).alpha(1f).setDuration(150).start();
        });
    }
    void setupFloating() {
        triggerBtn.setOnTouchListener(new View.OnTouchListener() {
            float downRawX, downRawY, startX, startY;
            boolean moved;
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downRawX = e.getRawX(); downRawY = e.getRawY();
                        startX = toolbar.getX(); startY = toolbar.getY(); moved = false;
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        float dx = e.getRawX() - downRawX, dy = e.getRawY() - downRawY;
                        if (!moved && Math.hypot(dx, dy) > dp(8)) {
                            moved = true;
                            hideSidePanel();
                            toolbar.setAlpha(1f);
                        }
                        if (moved) {
                            int rw = root.getWidth(), rh = root.getHeight();
                            float nx = startX + dx, ny = startY + dy;
                            nx = Math.max(-toolbar.getWidth() + dp(24), Math.min(rw - dp(24), nx));
                            ny = Math.max(dp(44), Math.min(rh - toolbar.getHeight() - dp(44), ny));
                            toolbar.setX(nx); toolbar.setY(ny);
                        }
                        return true;
                    case MotionEvent.ACTION_UP:
                        if (moved) {
                            float cx = toolbar.getX() + toolbar.getWidth() / 2f;
                            dockToolbar(cx < root.getWidth() / 2f);
                        } else if (toolbarTucked) {
                            untuckToolbar();
                        } else if (controlPanel.getVisibility() == View.VISIBLE) {
                            hideSidePanel();
                        } else {
                            showSidePanel();
                            toolbar.post(() -> clampToolbar());
                        }
                        return true;
                    case MotionEvent.ACTION_CANCEL:
                        return true;
                }
                return false;
            }
        });
    }
    void applySystemBars() {
        boolean full = connected && getResources().getConfiguration().orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE;
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            android.view.WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                if (full) {
                    c.hide(android.view.WindowInsets.Type.statusBars() | android.view.WindowInsets.Type.navigationBars());
                    c.setSystemBarsBehavior(android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                } else {
                    c.show(android.view.WindowInsets.Type.statusBars() | android.view.WindowInsets.Type.navigationBars());
                    int mask = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS |
                            android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                    c.setSystemBarsAppearance(isDark ? 0 : mask, mask);
                }
            }
        } else {
            View d = getWindow().getDecorView();
            if (full) d.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION |
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE |
                    View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
            else d.setSystemUiVisibility(isDark ? View.SYSTEM_UI_FLAG_VISIBLE
                    : (View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR));
        }
        if (root != null) root.requestApplyInsets();
    }
    @Override public void onBackPressed() {
        if(fileManager!=null){fileManager.back();return;}
        if(updateOverlay!=null){closeUpdate();return;}
        if (recovery.pending()) { disconnect("已取消重连"); return; }
        if (controlPanel != null && controlPanel.getVisibility() == View.VISIBLE) {
            if (qualityPage != 0) qualityNavigate(qualityPage == 1 ? 0 : 1);
            else hideSidePanel();
            return;
        }
        if (hideInputPanels()) return;
        if (connected) { disconnect(""); return; }
        super.onBackPressed();
    }
    void repositionToolbarOnRotate() {
        if (toolbar == null || !connected || toolbar.getVisibility() != View.VISIBLE) return;
        toolbar.post(() -> {
            int rw = root.getWidth(), rh = root.getHeight();
            if (rw == 0 || rh == 0) return;
            if (toolbarTucked) { dockToolbar(dockLeft); return; }
            int tw = toolbar.getWidth(), th = toolbar.getHeight();
            float x = dockLeft ? dp(6) : rw - tw - dp(6);
            float y = Math.max(dp(44), Math.min(rh - th - dp(44), toolbar.getY()));
            toolbar.animate().x(x).y(y).alpha(1f).setDuration(150).start();
        });
    }
    @Override public void onConfigurationChanged(android.content.res.Configuration c) {
        super.onConfigurationChanged(c);
        if (prefs != null && prefs.getInt("theme_mode", 0) == 0) {
            boolean nowDark = (c.uiMode & android.content.res.Configuration.UI_MODE_NIGHT_MASK)
                    == android.content.res.Configuration.UI_MODE_NIGHT_YES;
            if (nowDark != isDark) {
                if (!connected) { recreate(); return; }
                pendingTheme = true;
            }
        }
        if (surface != null) surface.requestLayout();
        if (touch != null) touch.invalidate();
        if (controlPanel != null && controlPanel.getVisibility() == View.VISIBLE) hideSidePanel();
        applySystemBars();
        repositionToolbarOnRotate();
    }
    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) applySystemBars();
    }
    @Override protected void onResume() {
        super.onResume();
        if (!connected) { refreshHistory(); refreshPresenceNow(); }
    }
    void refreshPresenceNow() {
        if (connected || !presenceRunning) return;
        ui.removeCallbacks(presenceTick);
        ui.post(presenceTick);
    }
    @Override protected void onDestroy() {
        if(fileManager!=null){try{fileManager.closeAll();}catch(Exception ignored){}fileManager=null;}
        closeUpdate();
        if (connectivity!=null) try { connectivity.unregisterNetworkCallback(networkEvents); } catch (RuntimeException ignored) {}
        presenceRunning=false; disconnect(null); super.onDestroy();
    }
}

// Only signed metadata can select the app, build, filename, size and digest.
final class Release {
    static String base() { return MainActivity.srvUpdateAndroid == null || MainActivity.srvUpdateAndroid.isEmpty() ? "" : MainActivity.srvUpdateAndroid + "/"; }
    static final String KEY="MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAst8WQx5EZxmCMlt/+62pU8CyUdVnjSNCv0JTmSQyYMw60UyhgLbRZaw2TB7/DrxAIu5sHWDxoFYbUkVnG4rbCGiObIO746azRn1Q9BelmB1xB/E0AlTClvTNWspUhrQ6TJ6BsYbc6RwPZenkbVGfZwYS9JF5y70DLoMds20n6Ku8g1vHTUOWifs6ZG455t5egi4iuKeVYFdE8l5xNtriQV6g0gUGEvr6ix90232biR8OsKNnYDrgRA2W64OpmejyKhyusyoqaSbnzxXjlL0EMiQMTGczPb8jc3R53q0SsxLbxx9rJHcoSooBBDvcmDoH0tH4KWLT5TDMaSJmsHA84wIDAQAB";
    static final int MAX=32*1024*1024;
    final String name,file,sha,notes;
    final int code,size;
    static boolean newer(long offered,long installed){return offered>installed;}
    static boolean valid(int code,String name,String file,long size){
        return code>0 && name.matches("[0-9]{1,6}(\\.[0-9]{1,6}){1,3}") &&
                file.equals("yuankong-mobile-"+name+".apk") && size>0 && size<=MAX;
    }
    static boolean signed(byte[] data,byte[] signature)throws Exception{
        java.security.Signature check=java.security.Signature.getInstance("SHA256withRSA");
        byte[] key=java.util.Base64.getDecoder().decode(KEY);
        check.initVerify(java.security.KeyFactory.getInstance("RSA").generatePublic(new java.security.spec.X509EncodedKeySpec(key)));
        check.update(data);return check.verify(signature);
    }
    static String hash(byte[] bytes)throws Exception{
        byte[] digest=java.security.MessageDigest.getInstance("SHA-256").digest(bytes);
        return String.format(java.util.Locale.ROOT,"%064x",new java.math.BigInteger(1,digest));
    }
    Release(byte[] envelope)throws Exception{
        JSONObject top=new JSONObject(new String(envelope,StandardCharsets.UTF_8));
        byte[] data=java.util.Base64.getDecoder().decode(top.getString("payload"));
        if(!signed(data,java.util.Base64.getDecoder().decode(top.getString("signature"))))throw new SecurityException();
        JSONObject info=new JSONObject(new String(data,StandardCharsets.UTF_8));
        name=info.getString("version");file=info.getString("file");code=info.getInt("code");
        size=info.getInt("size");sha=info.getString("sha256");notes=info.getString("notes");
        if(!info.getString("package").equals("cn.xjann.remote") || !valid(code,name,file,size) ||
           !sha.matches("[a-f0-9]{64}") || notes.length()>800)throw new SecurityException();
    }
    interface Progress { void update(int percent)throws java.io.IOException; }
    static byte[] fetch(String file,int size,Progress progress)throws Exception{
        if(base().isEmpty()) throw new java.io.IOException("未配置服务器更新地址");
        javax.net.ssl.HttpsURLConnection c=(javax.net.ssl.HttpsURLConnection)new java.net.URL(base()+file).openConnection();
        c.setInstanceFollowRedirects(false); c.setUseCaches(false);
        c.setConnectTimeout(8000); c.setReadTimeout(12000); c.setRequestProperty("Accept-Encoding","identity");
        try {
            if(c.getResponseCode()!=200)throw new java.io.IOException();
            int limit=size==0?16384:size;
            if(c.getContentLengthLong()>limit)throw new SecurityException();
            try(InputStream in=c.getInputStream()){
                ByteArrayOutputStream buf=new ByteArrayOutputStream(limit);
                int n,last=-1;byte[] chunk=new byte[16384];
                while((n=in.read(chunk))!=-1){
                    if(buf.size()+n>limit)throw new SecurityException();
                    buf.write(chunk,0,n);
                    int pct=(int)(100L*buf.size()/limit);
                    if(progress!=null && pct!=last){progress.update(pct);last=pct;}
                }
                if(size!=0 && buf.size()!=size)throw new java.io.IOException();
                return buf.toByteArray();
            }
        } finally { c.disconnect(); }
    }
    static Release current()throws Exception{return new Release(fetch("version.json",0,null));}
    byte[] download(Progress p)throws Exception{
        byte[] data=fetch(file,size,p);
        if(!hash(data).equals(sha)) throw new SecurityException();
        return data;
    }
}
