package cn.xjann.remote;

import android.content.Context;
import android.net.DhcpInfo;
import android.net.wifi.WifiManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Wake-on-LAN helpers for the Android controller. */
final class WakeSupport {
    private WakeSupport() {}

    static byte[] packet(String mac) {
        if (mac == null || !mac.matches("[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}")) return null;
        String[] parts = mac.split("[:-]");
        byte[] p = new byte[102];
        for (int i = 0; i < 6; i++) p[i] = (byte) 0xFF;
        byte[] addr = new byte[6];
        for (int i = 0; i < 6; i++) {
            try { addr[i] = (byte) Integer.parseInt(parts[i], 16); }
            catch (NumberFormatException e) { return null; }
        }
        for (int i = 6; i < p.length; i++) p[i] = addr[(i - 6) % 6];
        return p;
    }

    static List<String> targets(Context ctx) {
        List<String> out = new ArrayList<>();
        out.add("255.255.255.255");
        try {
            WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                DhcpInfo info = wm.getDhcpInfo();
                if (info != null && info.ipAddress != 0 && info.netmask != 0) {
                    int b = (info.ipAddress & info.netmask) | ~info.netmask;
                    String ip = String.format("%d.%d.%d.%d", (b >>> 24) & 255, (b >>> 16) & 255, (b >>> 8) & 255, b & 255);
                    if (!out.contains(ip)) out.add(ip);
                }
            }
        } catch (Exception ignored) {}
        try {
            for (NetworkInterface ni : java.util.Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    if (ia == null || !(ia.getAddress() instanceof java.net.Inet4Address)) continue;
                    InetAddress br = ia.getBroadcast();
                    if (br != null) {
                        String s = br.getHostAddress();
                        if (s != null && !out.contains(s)) out.add(s);
                    }
                }
            }
        } catch (Exception ignored) {}
        return out;
    }

    /** Send a magic packet on the phone's current LAN. Returns number of packets sent. */
    static int sendDirect(Context ctx, String mac) {
        byte[] p = packet(mac);
        if (p == null) return 0;
        int sent = 0;
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            for (String target : targets(ctx)) {
                for (int port : new int[]{9, 7}) {
                    try {
                        DatagramPacket dp = new DatagramPacket(p, p.length, InetAddress.getByName(target), port);
                        sock.send(dp);
                        sent++;
                    } catch (Exception ignored) {}
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (sock != null) sock.close();
        }
        return sent;
    }

    /** Ask the directory host (on the target's LAN) to broadcast the wake packet. */
    static boolean wakeViaDirectory(String code, String token) throws Exception {
        if (MainActivity.srvDirectory == null || MainActivity.srvDirectory.isEmpty()) throw new java.io.IOException("未配置服务器");
        HttpURLConnection c = (HttpURLConnection) new URL(MainActivity.srvDirectory + "/wake").openConnection();
        MainActivity.configureServerConnection(c, MainActivity.srvTlsFp);
        c.setRequestMethod("POST");
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setConnectTimeout(5000);
        c.setReadTimeout(7000);
        c.setRequestProperty("Content-Type", "application/json");
        if (MainActivity.srvDirToken != null && !MainActivity.srvDirToken.isEmpty()) c.setRequestProperty("X-Dir-Token", MainActivity.srvDirToken);
        c.setDoOutput(true);
        JSONObject body = new JSONObject();
        body.put("code", code);
        body.put("token", token);
        byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
        try (OutputStream out = c.getOutputStream()) { out.write(data); }
        int status = c.getResponseCode();
        InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        if (in != null) {
            byte[] b = new byte[2048]; int n;
            while ((n = in.read(b)) > 0) buf.write(b, 0, n);
            in.close();
        }
        c.disconnect();
        String text = new String(buf.toByteArray(), StandardCharsets.UTF_8);
        JSONObject r = new JSONObject(text);
        if (status == 200 && r.optBoolean("ok")) return true;
        throw new Exception(r.optString("error", "HTTP " + status));
    }
}
