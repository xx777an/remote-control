package cn.xjann.remote;

import org.json.JSONObject;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.SocketException;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.SSLSocket;

/** Keeps the host privacy overlay open while enabled, and toggles lock-on-disconnect. */
final class PrivacyLink {
    interface Dialer { SSLSocket open(String host, int port) throws Exception; }
    interface Listener { void onStopped(String reason); }

    final Object ctx;
    final String target, token;
    final int port;
    final Dialer dialer;
    final Listener listener;
    volatile boolean running;
    volatile SSLSocket socket;
    Thread thread;

    PrivacyLink(Object ctx, String target, int port, String token, Dialer dialer, Listener listener) {
        this.ctx = ctx; this.target = target; this.port = port; this.token = token;
        this.dialer = dialer; this.listener = listener;
    }

    void start() {
        if (running) return;
        running = true;
        thread = new Thread(this::loop, "privacy");
        thread.start();
    }

    void stop() {
        running = false;
        closeQuietly(socket);
        socket = null;
        if (thread != null) thread.interrupt();
    }

    static String readLine(InputStream in) throws Exception {
        java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
        while (true) {
            int c = in.read();
            if (c < 0 || c == '\n') break;
            if (c != '\r') b.write(c);
            if (b.size() > 4096) break;
        }
        return new String(b.toByteArray(), StandardCharsets.UTF_8);
    }

    static void closeQuietly(SSLSocket s) {
        if (s == null) return;
        try { s.close(); } catch (Exception ignored) {}
    }

    void loop() {
        int wait = 500;
        while (running) {
            SSLSocket s = null;
            try {
                s = dialer.open(target, port);
                if (!running) { closeQuietly(s); return; }
                s.setSoTimeout(8000);
                OutputStream out = s.getOutputStream();
                InputStream in = s.getInputStream();
                out.write(("PRIVACY " + token + " on\n").getBytes(StandardCharsets.UTF_8));
                out.flush();
                JSONObject hs = new JSONObject(readLine(in));
                if (!hs.optBoolean("ok")) {
                    String error = hs.optString("error", "");
                    running = false;
                    if ("unauthorized".equals(error)) listener.onStopped("会话已失效");
                    else if ("console".equals(error)) listener.onStopped("电脑未登录，隐私模式不可用");
                    else listener.onStopped("隐私模式不可用");
                    closeQuietly(s);
                    return;
                }
                socket = s;
                wait = 500;
                // The gateway keeps the overlay up for as long as this socket stays open.
                while (running && socket == s) {
                    if (in.read() < 0) break;
                }
            } catch (Exception e) {
                if (!running) return;
                if (e instanceof SocketException && socket == null) {
                    // connection attempt failed; retry
                }
            } finally {
                closeQuietly(s);
                if (socket == s) socket = null;
            }
            if (!running) return;
            try { Thread.sleep(wait); } catch (InterruptedException e) { return; }
            wait = Math.min(wait * 2, 5000);
        }
    }

    static void setLockOn(Dialer dialer, String target, int port, String token, boolean on) throws Exception {
        SSLSocket s = null;
        try {
            s = dialer.open(target, port);
            s.setSoTimeout(8000);
            OutputStream out = s.getOutputStream();
            InputStream in = s.getInputStream();
            out.write(("LOCKON " + token + (on ? " on" : " off") + "\n").getBytes(StandardCharsets.UTF_8));
            out.flush();
            JSONObject hs = new JSONObject(readLine(in));
            if (!hs.optBoolean("ok")) throw new Exception(hs.optString("error", "failed"));
        } finally {
            closeQuietly(s);
        }
    }
}
