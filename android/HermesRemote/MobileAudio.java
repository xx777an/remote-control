package cn.xjann.remote;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Handler;
import android.os.Looper;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import javax.net.ssl.SSLSocket;
import org.json.JSONObject;

/** Play the controlled PC's audio: raw Opus packets -> MediaCodec -> AudioTrack. */
public final class MobileAudio {
    static final int OPUSHEAD = 4, OPUS = 5, MAX_PACKET = 8192;

    public interface Dialer { SSLSocket open(String target, int port) throws Exception; }
    public interface Listener { void onStopped(String reason); }

    public static final class Session {
        final Context ctx;
        final Handler ui = new Handler(Looper.getMainLooper());
        final String target, token;
        final int port;
        final Dialer dialer;
        final Listener listener;
        volatile boolean running = true;
        volatile SSLSocket socket;
        Thread worker;

        public Session(Context ctx, String target, int port, String token, Dialer dialer, Listener listener) {
            this.ctx = ctx.getApplicationContext();
            this.target = target; this.port = port; this.token = token;
            this.dialer = dialer; this.listener = listener;
        }

        public void start() {
            if (worker != null) return;
            worker = new Thread(this::loop, "audio-sync");
            worker.start();
        }

        public void stop() {
            running = false;
            closeQuietly(socket);
            Thread t = worker;
            if (t != null) t.interrupt();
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
                Player player = null;
                try {
                    s = dialer.open(target, port);
                    if (!running) return;
                    s.setSoTimeout(8000);
                    OutputStream out = s.getOutputStream();
                    InputStream in = s.getInputStream();
                    out.write(("AUDIO " + token + "\n").getBytes(StandardCharsets.UTF_8));
                    out.flush();
                    JSONObject hs = new JSONObject(MobileClipboard.readLine(in));
                    if (!hs.optBoolean("ok")) {
                        String error = hs.optString("error", "");
                        if ("unauthorized".equals(error)) { stopped("会话已失效"); return; }
                        if ("console".equals(error)) { stopped("电脑未登录，声音不可用"); return; }
                        stopped("电脑声音不可用"); return;
                    }
                    android.util.Log.i("HermesRemote", "audio handshake ok");
                    socket = s;
                    wait = 500;
                    int packetsRead = 0;
                    while (running && socket == s) {
                        byte[] h = new byte[5];
                        if (MobileClipboard.readFully(in, h, 0, 5) != 5) throw new IOException("eof");
                        int kind = h[0] & 255;
                        int len = ((h[1] & 255) << 24) | ((h[2] & 255) << 16) | ((h[3] & 255) << 8) | (h[4] & 255);
                        if (len < 0 || len > MAX_PACKET) throw new IOException("large");
                        byte[] body = new byte[len];
                        if (len > 0 && MobileClipboard.readFully(in, body, 0, len) != len) throw new IOException("body");
                        if (kind == OPUSHEAD) {
                            if (player == null && len >= 19 && body[0] == 'O' && body[1] == 'p' && body[2] == 'u'
                                    && body[3] == 's' && body[4] == 'H' && body[5] == 'e' && body[6] == 'a' && body[7] == 'd') {
                                try {
                                    player = new Player(body);
                                    player.start();
                                    android.util.Log.i("HermesRemote", "audio player ready");
                                } catch (Throwable t) {
                                    android.util.Log.w("HermesRemote", "audio player failed " + t.getClass().getSimpleName());
                                    stopped("手机无法播放电脑声音"); return;
                                }
                            }
                            continue;
                        }
                        if (kind == OPUS) {
                            if (player == null) throw new IOException("no header");
                            player.enqueue(body);
                            packetsRead++;
                            if (packetsRead == 1 || packetsRead == 100)
                                android.util.Log.i("HermesRemote", "audio packets " + packetsRead);
                        }
                    }
                } catch (Exception e) {
                    if (!running) return;
                    if (player == null) {
                        String m = e == null ? "" : String.valueOf(e.getMessage());
                        if (m.contains("unauthorized")) { stopped("会话已失效"); return; }
                    }
                } finally {
                    if (player != null) player.stop();
                    closeQuietly(s);
                    if (socket == s) socket = null;
                }
                if (!running) return;
                try { Thread.sleep(wait); } catch (InterruptedException e) { return; }
                wait = Math.min(5000, wait * 2);
            }
        }

        static void closeQuietly(SSLSocket s) {
            if (s == null) return;
            try { s.close(); } catch (Exception ignored) { }
        }
    }

    static final class Player {
        static final int MAX_QUEUE = 24;
        final MediaCodec codec;
        final AudioTrack track;
        final ArrayDeque<byte[]> queue = new ArrayDeque<>();
        final Object lock = new Object();
        final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        volatile boolean running = true;
        Thread thread;

        Player(byte[] head) throws Exception {
            MediaFormat fmt = MediaFormat.createAudioFormat("audio/opus", 48000, 2);
            fmt.setByteBuffer("csd-0", ByteBuffer.wrap(head));
            fmt.setByteBuffer("csd-1", ByteBuffer.allocate(8));
            fmt.setByteBuffer("csd-2", ByteBuffer.allocate(8));
            codec = MediaCodec.createDecoderByType("audio/opus");
            try {
                codec.configure(fmt, null, null, 0);
                codec.start();
                int min = AudioTrack.getMinBufferSize(48000, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
                if (min <= 0) min = 7680;
                track = new AudioTrack.Builder()
                        .setAudioAttributes(new AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_MEDIA)
                                .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
                        .setAudioFormat(new AudioFormat.Builder()
                                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                                .setSampleRate(48000)
                                .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).build())
                        .setBufferSizeInBytes(Math.max(min, 7680))
                        .setTransferMode(AudioTrack.MODE_STREAM)
                        .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                        .build();
                if (track.getState() != AudioTrack.STATE_INITIALIZED) throw new IOException("audiotrack");
                track.play();
            } catch (Exception e) {
                try { codec.release(); } catch (Exception ignored) { }
                throw e;
            }
        }

        void start() {
            thread = new Thread(this::decode, "audio-decode");
            thread.start();
        }

        void enqueue(byte[] packet) {
            synchronized (lock) {
                if (queue.size() >= MAX_QUEUE) queue.removeFirst();
                queue.addLast(packet);
                lock.notifyAll();
            }
        }

        void decode() {
            android.util.Log.i("HermesRemote", "audio decode thread");
            long pts = 0;
            byte[] pending = null;
            int outputs = 0;
            try {
                while (running) {
                    if (pending == null) {
                        synchronized (lock) {
                            pending = queue.pollFirst();
                            if (pending == null) {
                                lock.wait(60);
                                continue;
                            }
                        }
                    }
                    int in = codec.dequeueInputBuffer(5000);
                    if (in >= 0) {
                        ByteBuffer b = codec.getInputBuffer(in);
                        if (b != null) {
                            b.clear();
                            b.put(pending);
                            codec.queueInputBuffer(in, 0, pending.length, pts, 0);
                            if (pts == 0) android.util.Log.i("HermesRemote", "audio fed " + pending.length);
                            pts += 10000;
                        }
                        pending = null;
                    }
                    while (true) {
                        int out = codec.dequeueOutputBuffer(info, 0);
                        if (out >= 0) {
                            if (outputs == 0) android.util.Log.i("HermesRemote", "audio first out size=" + info.size);
                            ByteBuffer ob = codec.getOutputBuffer(out);
                            if (ob != null && info.size > 0) {
                                byte[] pcm = new byte[info.size];
                                ob.position(info.offset);
                                ob.get(pcm, 0, info.size);
                                track.write(pcm, 0, pcm.length);
                                outputs++;
                                if (outputs == 1 || outputs == 50)
                                    android.util.Log.i("HermesRemote", "audio pcm outputs " + outputs);
                            }
                            codec.releaseOutputBuffer(out, false);
                        } else {
                            break;
                        }
                    }
                    Thread.sleep(2);
                }
            } catch (InterruptedException ignored) {
            } catch (Exception e) {
                if (running) android.util.Log.w("HermesRemote", "audio decode stopped " + e.getClass().getSimpleName());
            }
        }

        void stop() {
            running = false;
            synchronized (lock) { lock.notifyAll(); }
            try { if (thread != null) thread.join(400); } catch (InterruptedException ignored) { }
            try { track.pause(); track.flush(); track.stop(); } catch (Exception ignored) { }
            try { track.release(); } catch (Exception ignored) { }
            try { codec.stop(); } catch (Exception ignored) { }
            try { codec.release(); } catch (Exception ignored) { }
        }
    }
}
