package cn.xjann.remote;

import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;
import java.util.Arrays;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import javax.net.ssl.SSLSocket;
import org.json.JSONObject;

/** Optional text clipboard sync over a separate CLIP channel in an active session. */
public final class MobileClipboard {
    static final int HEARTBEAT = 0, TEXT = 1, REQUEST = 2, EMPTY = 3;
    static final int IMAGE = 6, FILEBEGIN = 7, FILEDATA = 8, FILEEND = 9, FILESDONE = 10;
    static final int MAX_TEXT = 1024 * 1024;
    static final int MAX_IMAGE = 32 * 1024 * 1024 + 124;
    static final int MAX_META = 4096;
    static final int MAX_CHUNK = 256 * 1024;

    public interface Dialer { SSLSocket open(String target, int port) throws Exception; }
    public interface Listener {
        void onStopped(String reason);
        void onToast(String message);
    }

    static byte[] header(int kind, int len) {
        return new byte[]{(byte) kind, (byte) (len >>> 24), (byte) (len >>> 16), (byte) (len >>> 8), (byte) len};
    }

    static boolean validText(String text) {
        if (text == null || text.isEmpty() || text.indexOf('\0') >= 0) return false;
        return text.getBytes(StandardCharsets.UTF_8).length <= MAX_TEXT;
    }

    static byte[] pack(int kind, String text) {
        byte[] body = text == null ? new byte[0] : text.getBytes(StandardCharsets.UTF_8);
        if (body.length > MAX_TEXT) throw new IllegalArgumentException("large");
        byte[] out = new byte[5 + body.length];
        System.arraycopy(header(kind, body.length), 0, out, 0, 5);
        System.arraycopy(body, 0, out, 5, body.length);
        return out;
    }

    static byte[] packBytes(int kind, byte[] body) {
        if (body == null) body = new byte[0];
        byte[] out = new byte[5 + body.length];
        System.arraycopy(header(kind, body.length), 0, out, 0, 5);
        System.arraycopy(body, 0, out, 5, body.length);
        return out;
    }

    static int readFully(InputStream in, byte[] b, int off, int len) throws IOException {
        int done = 0;
        while (done < len) {
            int n = in.read(b, off + done, len - done);
            if (n < 0) return done;
            done += n;
        }
        return done;
    }

    static String readLine(InputStream in) throws IOException {
        StringBuilder b = new StringBuilder();
        while (b.length() < 4096) {
            int c = in.read();
            if (c < 0) throw new IOException("eof");
            if (c == '\n') return b.toString();
            if (c != '\r') b.append((char) c);
        }
        throw new IOException("line");
    }

    static byte[] le32(byte[] b, int v) {
        return new byte[]{(byte) v, (byte) (v >>> 8), (byte) (v >>> 16), (byte) (v >>> 24)};
    }

    static int readLE32(byte[] b, int off) {
        return (b[off] & 255) | ((b[off + 1] & 255) << 8) | ((b[off + 2] & 255) << 16) | ((b[off + 3] & 255) << 24);
    }

    static int readLE16(byte[] b, int off) {
        return (b[off] & 255) | ((b[off + 1] & 255) << 8);
    }

    /** Add the 14-byte BITMAPFILEHEADER to a packed Windows DIB. */
    static byte[] dibToBmp(byte[] dib) {
        if (dib == null || dib.length < 40) return null;
        int head = readLE32(dib, 0);
        if (head != 40 && head != 124) return null;
        int bpp = readLE16(dib, 14);
        int clrUsed = readLE32(dib, 32);
        if (bpp != 24 && bpp != 32) return null;
        int palette = bpp <= 8 ? (clrUsed != 0 ? clrUsed : (1 << bpp)) : 0;
        int offset = 14 + head + palette * 4;
        if (offset > 14 + dib.length) return null;
        int total = 14 + dib.length;
        byte[] bmp = new byte[total];
        bmp[0] = 'B'; bmp[1] = 'M';
        bmp[2] = (byte) total; bmp[3] = (byte) (total >>> 8); bmp[4] = (byte) (total >>> 16); bmp[5] = (byte) (total >>> 24);
        bmp[10] = (byte) offset; bmp[11] = (byte) (offset >>> 8); bmp[12] = (byte) (offset >>> 16); bmp[13] = (byte) (offset >>> 24);
        System.arraycopy(dib, 0, bmp, 14, dib.length);
        return bmp;
    }

    static String safeName(String raw) {
        if (raw == null) return "file";
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < raw.length() && b.length() < 120; i++) {
            char c = raw.charAt(i);
            if (c < 32 || "/\\\\:*?\"<>|".indexOf(c) >= 0) b.append('_'); else b.append(c);
        }
        String name = b.toString().trim();
        if (name.isEmpty() || name.equals(".") || name.equals("..")) name = "file";
        return name;
    }

    public static final class Session {
        final Context ctx;
        final Handler ui = new Handler(Looper.getMainLooper());
        final String target, token;
        final int port;
        final Dialer dialer;
        final Listener listener;
        volatile boolean running = true;
        volatile SSLSocket socket;
        volatile String ignoreMediaSig = "";
        Thread worker;

        public Session(Context ctx, String target, int port, String token, Dialer dialer, Listener listener) {
            this.ctx = ctx.getApplicationContext();
            this.target = target; this.port = port; this.token = token;
            this.dialer = dialer; this.listener = listener;
        }

        public void start() {
            if (worker != null) return;
            worker = new Thread(this::loop, "clipboard-sync");
            worker.start();
        }

        public void stop() {
            running = false;
            closeQuietly(socket);
            Thread t = worker;
            if (t != null) t.interrupt();
        }

        void notice(String message) {
            if (listener != null && running) ui.post(() -> { if (running) listener.onToast(message); });
        }

        void stopped(String reason) {
            if (!running) return;
            running = false;
            closeQuietly(socket);
            if (listener != null) ui.post(() -> listener.onStopped(reason));
        }

        void loop() {
            int wait = 500;
            while (running) {
                SSLSocket s = null;
                Poller poller = null;
                try {
                    s = dialer.open(target, port);
                    if (!running) return;
                    s.setSoTimeout(8000);
                    OutputStream out = s.getOutputStream();
                    InputStream in = s.getInputStream();
                    out.write(("CLIP " + token + "\n").getBytes(StandardCharsets.UTF_8));
                    out.flush();
                    JSONObject hs = new JSONObject(readLine(in));
                    if (!hs.optBoolean("ok")) {
                        String error = hs.optString("error", "");
                        if ("unauthorized".equals(error)) { stopped("会话已失效"); return; }
                        if ("console".equals(error)) { stopped("电脑未登录，剪贴板同步不可用"); return; }
                        throw new IOException("unavailable");
                    }
                    socket = s;
                    wait = 500;
                    Conn conn = new Conn(s, out);
                    // Baseline: do not replay the phone's existing clipboard on connect.
                    conn.seen = localText();
                    poller = new Poller(conn);
                    poller.start();
                    FileOutputStream fileOut = null;
                    long fileExpected = 0, fileWritten = 0;
                    List<Uri> fileUris = new ArrayList<>();
                    while (running && socket == s) {
                        byte[] h = new byte[5];
                        if (readFully(in, h, 0, 5) != 5) throw new IOException("eof");
                        int kind = h[0] & 255;
                        int len = ((h[1] & 255) << 24) | ((h[2] & 255) << 16) | ((h[3] & 255) << 8) | (h[4] & 255);
                        int cap;
                        switch (kind) {
                            case TEXT: cap = MAX_TEXT; break;
                            case IMAGE: cap = MAX_IMAGE; break;
                            case FILEBEGIN: cap = MAX_META; break;
                            case FILEDATA: cap = MAX_CHUNK; break;
                            case HEARTBEAT: case EMPTY: case FILEEND: case FILESDONE: cap = 0; break;
                            default: throw new IOException("kind");
                        }
                        if (len < 0 || len > cap) throw new IOException("large");
                        byte[] body = new byte[len];
                        if (len > 0 && readFully(in, body, 0, len) != len) throw new IOException("body");
                        if (kind == HEARTBEAT || kind == EMPTY) continue;
                        if (kind == IMAGE) {
                            if (!applyImage(body)) throw new IOException("image");
                            conn.seen = null;
                            notice("已同步电脑图片");
                            continue;
                        }
                        if (kind == FILEBEGIN) {
                            if (fileOut != null) { try { fileOut.close(); } catch (Exception ignored) {} fileOut = null; }
                            JSONObject meta = new JSONObject(new String(body, StandardCharsets.UTF_8));
                            String name = safeName(meta.optString("name", "file"));
                            long size = meta.optLong("size", -1);
                            if (size < 0 || size > MAX_IMAGE) throw new IOException("file size");
                            File f = uniqueFile(name);
                            fileOut = new FileOutputStream(f);
                            fileExpected = size; fileWritten = 0;
                            fileUris.add(contentUri(f));
                            continue;
                        }
                        if (kind == FILEDATA) {
                            if (fileOut == null) throw new IOException("no file");
                            if (fileWritten + body.length > fileExpected) throw new IOException("file overflow");
                            fileOut.write(body);
                            fileWritten += body.length;
                            continue;
                        }
                        if (kind == FILEEND) {
                            if (fileOut != null) {
                                try { fileOut.close(); } finally { fileOut = null; }
                            }
                            continue;
                        }
                        if (kind == FILESDONE) {
                            if (fileOut != null) { try { fileOut.close(); } catch (Exception ignored) {} fileOut = null; }
                            if (!fileUris.isEmpty()) {
                                applyMedia(fileUris);
                                notice("已同步 " + fileUris.size() + " 个文件");
                                conn.seen = null;
                            }
                            fileUris.clear();
                            continue;
                        }
                        if (kind == TEXT) {
                            String text = new String(body, StandardCharsets.UTF_8);
                            if (!validText(text)) throw new IOException("text");
                            synchronized (conn) {
                                if (text.equals(conn.seen)) continue;
                                if (applyLocal(text)) conn.seen = text;
                            }
                        }
                    }
                } catch (Exception e) {
                    if (!running) return;
                    String m = e == null ? "" : String.valueOf(e.getMessage());
                    if (m.contains("unauthorized")) { stopped("会话已失效"); return; }
                } finally {
                    if (poller != null) poller.finish();
                    closeQuietly(s);
                    if (socket == s) socket = null;
                }
                if (!running) return;
                try { Thread.sleep(wait); } catch (InterruptedException e) { return; }
                wait = Math.min(5000, wait * 2);
            }
        }

        final class Conn {
            final SSLSocket s;
            final OutputStream out;
            String seen;
            long lastWrite = SystemClock.elapsedRealtime();

            Conn(SSLSocket s, OutputStream out) { this.s = s; this.out = out; }

            synchronized void send(int kind, String text) throws IOException {
                byte[] packet = pack(kind, text);
                out.write(packet);
                out.flush();
                lastWrite = SystemClock.elapsedRealtime();
            }

            synchronized void sendBytes(int kind, byte[] body) throws IOException {
                byte[] packet = packBytes(kind, body);
                out.write(packet);
                out.flush();
                lastWrite = SystemClock.elapsedRealtime();
            }
        }

        final class Poller extends Thread {
            final Conn conn;
            volatile boolean alive = true;

            Poller(Conn conn) { super("clipboard-poll"); this.conn = conn; }

            void finish() {
                alive = false;
                interrupt();
            }

            @Override public void run() {
                String sentMedia = "";
                while (running && alive && socket == conn.s) {
                    try {
                        String sig = clipboardSig();
                        if (sig != null && !sig.equals(sentMedia)) {
                            sentMedia = sig;
                            if (!sig.equals(ignoreMediaSig)) {
                                boolean ok = sendLocalMedia(conn);
                                conn.seen = null;
                                android.util.Log.i("HermesRemote", "clipboard media sent ok=" + ok);
                            }
                        }
                        String text = localText();
                        synchronized (conn) {
                            if (text != null && !text.equals(conn.seen)) {
                                if (validText(text)) {
                                    conn.seen = text;
                                    conn.send(TEXT, text);
                                    android.util.Log.i("HermesRemote", "clipboard sent " + text.length());
                                }
                            }
                            if (SystemClock.elapsedRealtime() - conn.lastWrite >= 2000) conn.send(HEARTBEAT, null);
                        }
                        sleep(350);
                    } catch (IOException e) {
                        closeQuietly(conn.s);
                        return;
                    } catch (InterruptedException e) {
                        return;
                    } catch (RuntimeException e) {
                        closeQuietly(conn.s);
                        return;
                    }
                }
            }
        }

        String clipboardSig() {
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null) return null;
                ClipData clip = cm.getPrimaryClip();
                if (clip == null || clip.getItemCount() == 0) return null;
                ClipDescription desc = clip.getDescription();
                if (desc == null) return null;
                StringBuilder b = new StringBuilder();
                b.append(desc.getTimestamp()).append('|');
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u == null) return null;
                    b.append(u).append('|');
                }
                return b.toString();
            } catch (RuntimeException e) { return null; }
        }

        String uriName(Uri u) {
            Cursor c = null;
            try {
                c = ctx.getContentResolver().query(u, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
                if (c != null && c.moveToFirst()) {
                    int idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                    if (idx >= 0) {
                        String n = c.getString(idx);
                        if (n != null && !n.isEmpty()) return safeName(n);
                    }
                }
            } catch (Exception ignored) {
            } finally { if (c != null) try { c.close(); } catch (Exception ignored) {} }
            String last = u.getLastPathSegment();
            return safeName(last == null ? "file" : last);
        }

        long uriSize(Uri u) {
            Cursor c = null;
            try {
                c = ctx.getContentResolver().query(u, new String[]{OpenableColumns.SIZE}, null, null, null);
                if (c != null && c.moveToFirst()) {
                    int idx = c.getColumnIndex(OpenableColumns.SIZE);
                    if (idx >= 0 && !c.isNull(idx)) return c.getLong(idx);
                }
            } catch (Exception ignored) {
            } finally { if (c != null) try { c.close(); } catch (Exception ignored) {} }
            return -1;
        }

        byte[] readUri(Uri u, int cap) {
            InputStream in = null;
            try {
                in = ctx.getContentResolver().openInputStream(u);
                if (in == null) return null;
                java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[64 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) {
                    if (out.size() + n > cap) return null;
                    out.write(buf, 0, n);
                }
                return out.toByteArray();
            } catch (Exception e) {
                return null;
            } finally { if (in != null) try { in.close(); } catch (Exception ignored) {} }
        }

        boolean sendLocalMedia(Conn conn) {
            InputStream in = null;
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null) return false;
                ClipData clip = cm.getPrimaryClip();
                if (clip == null || clip.getItemCount() == 0) return false;
                int count = clip.getItemCount();
                List<Uri> uris = new ArrayList<>();
                for (int i = 0; i < count; i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u == null) return false;
                    uris.add(u);
                }
                if (uris.isEmpty()) return false;
                String firstMime = ctx.getContentResolver().getType(uris.get(0));
                if (uris.size() == 1 && firstMime != null && firstMime.startsWith("image/")) {
                    byte[] data = readUri(uris.get(0), MAX_IMAGE);
                    if (data == null || data.length == 0) return false;
                    conn.sendBytes(IMAGE, data);
                    notice("已发送图片到电脑");
                    return true;
                }
                int sent = 0;
                long total = 0;
                final int MAX_FILE = 32 * 1024 * 1024;
                final long MAX_TOTAL = 128L * 1024 * 1024;
                for (Uri u : uris) {
                    if (sent >= 16) break;
                    long size = uriSize(u);
                    if (size < 0 || size > MAX_FILE || total + size > MAX_TOTAL) continue;
                    String name = uriName(u);
                    JSONObject meta = new JSONObject();
                    meta.put("name", name);
                    meta.put("size", size);
                    byte[] mb = meta.toString().getBytes(StandardCharsets.UTF_8);
                    if (mb.length > MAX_META) continue;
                    in = ctx.getContentResolver().openInputStream(u);
                    if (in == null) continue;
                    conn.sendBytes(FILEBEGIN, mb);
                    long written = 0;
                    byte[] buf = new byte[64 * 1024];
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        written += n;
                        if (written > MAX_FILE) throw new IOException("large");
                        byte[] chunk = n == buf.length ? Arrays.copyOf(buf, n) : Arrays.copyOf(buf, n);
                        conn.sendBytes(FILEDATA, chunk);
                    }
                    try { in.close(); } catch (Exception ignored) {}
                    in = null;
                    conn.sendBytes(FILEEND, null);
                    sent++;
                    total += written;
                }
                if (sent > 0) {
                    conn.sendBytes(FILESDONE, null);
                    notice("已发送 " + sent + " 个文件到电脑");
                    return true;
                }
                return false;
            } catch (Exception e) {
                try { if (in != null) in.close(); } catch (Exception ignored) {}
                android.util.Log.w("HermesRemote", "clipboard send media: " + e.getClass().getSimpleName());
                return false;
            }
        }

        String localText() {
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null) return null;
                ClipData clip = cm.getPrimaryClip();
                if (clip == null || clip.getItemCount() == 0) return null;
                ClipData.Item item = clip.getItemAt(0);
                if (item.getUri() != null || item.getIntent() != null) return null;
                CharSequence cs = item.coerceToText(ctx);
                if (cs == null) return null;
                String text = cs.toString();
                return validText(text) ? text : null;
            } catch (RuntimeException e) {
                return null;
            }
        }

        boolean applyLocal(String text) {
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null) return false;
                cm.setPrimaryClip(ClipData.newPlainText("", text));
                android.util.Log.i("HermesRemote", "clipboard applied " + text.length());
                return true;
            } catch (RuntimeException e) {
                return false;
            }
        }

        File clipboardDir() {
            File d = new File(ctx.getFilesDir(), "clipboard");
            if (!d.isDirectory()) d.mkdirs();
            return d;
        }

        File uniqueFile(String raw) {
            String name = safeName(raw);
            File d = clipboardDir();
            File f = new File(d, name);
            if (!f.exists()) return f;
            String base = name, ext = "";
            int dot = name.lastIndexOf('.');
            if (dot > 0) { base = name.substring(0, dot); ext = name.substring(dot); }
            for (int i = 1; i < 1000; i++) {
                File alt = new File(d, base + " (" + i + ")" + ext);
                if (!alt.exists()) return alt;
            }
            return new File(d, System.currentTimeMillis() + "_" + name);
        }

        Uri contentUri(File f) {
            return new Uri.Builder().scheme("content").authority(ClipboardFilesProvider.AUTHORITY)
                    .appendPath(f.getName()).build();
        }

        boolean applyMedia(List<Uri> uris) {
            if (uris == null || uris.isEmpty()) return false;
            try {
                ClipboardManager cm = (ClipboardManager) ctx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm == null) return false;
                ClipData clip = null;
                for (Uri u : uris) {
                    if (clip == null) clip = ClipData.newUri(ctx.getContentResolver(), "HermesRemote", u);
                    else clip.addItem(new ClipData.Item(u));
                }
                cm.setPrimaryClip(clip);
                ignoreMediaSig = clipboardSig();
                android.util.Log.i("HermesRemote", "clipboard media applied " + uris.size());
                return true;
            } catch (RuntimeException e) { return false; }
        }

        boolean applyImage(byte[] dib) {
            try {
                byte[] bmp = dibToBmp(dib);
                if (bmp == null) return false;
                Bitmap bm = BitmapFactory.decodeByteArray(bmp, 0, bmp.length);
                if (bm == null) return false;
                File f = new File(clipboardDir(), "image_" + System.currentTimeMillis() + ".png");
                try (FileOutputStream out = new FileOutputStream(f)) {
                    if (!bm.compress(Bitmap.CompressFormat.PNG, 100, out)) return false;
                }
                List<Uri> list = new ArrayList<>();
                list.add(contentUri(f));
                return applyMedia(list);
            } catch (Exception e) { return false; }
        }

        void closeQuietly(SSLSocket s) {
            if (s == null) return;
            try { s.close(); } catch (Exception ignored) { }
        }
    }
}
