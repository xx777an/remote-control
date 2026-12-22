package cn.xjann.remote;

import android.content.Context;
import java.io.File;
import java.io.FileOutputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.Date;
import java.util.Locale;

/** Small local logger: keeps a ring buffer and appends to filesDir/yuankong.log. */
public final class AppLog {
    private static final int MAX_FILE = 512 * 1024;
    private static final int MAX_LINES = 1200;
    private static final Object LOCK = new Object();
    private static final ArrayDeque<String> LINES = new ArrayDeque<>();
    private static File logFile;
    private static final SimpleDateFormat FMT = new SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US);

    private AppLog() {}

    public static void init(Context ctx) {
        if (ctx == null) return;
        synchronized (LOCK) {
            if (logFile == null) {
                logFile = new File(ctx.getApplicationContext().getFilesDir(), "yuankong.log");
                loadTailLocked();
            }
        }
        final Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            public void uncaughtException(Thread t, Throwable e) {
                try {
                    StringBuilder sb = new StringBuilder("FATAL in ").append(t.getName()).append(": ");
                    sb.append(e.toString());
                    for (StackTraceElement el : e.getStackTrace()) sb.append("\n  at ").append(el);
                    write("E", "crash", sb.toString());
                } catch (Throwable ignored) {}
                if (prev != null) prev.uncaughtException(t, e);
            }
        });
    }

    public static void i(String tag, String msg) { write("I", tag, msg); }
    public static void w(String tag, String msg) { write("W", tag, msg); }
    public static void e(String tag, String msg) { write("E", tag, msg); }

    private static void loadTailLocked() {
        if (logFile == null || !logFile.isFile()) return;
        try (RandomAccessFile raf = new RandomAccessFile(logFile, "r")) {
            long len = raf.length();
            long start = Math.max(0, len - MAX_FILE);
            raf.seek(start);
            byte[] buf = new byte[(int) (len - start)];
            raf.readFully(buf);
            String text = new String(buf, StandardCharsets.UTF_8);
            for (String line : text.split("\n")) {
                if (line.isEmpty()) continue;
                LINES.addLast(line);
                while (LINES.size() > MAX_LINES) LINES.removeFirst();
            }
        } catch (Throwable ignored) {}
    }

    private static void write(String level, String tag, String msg) {
        String ts;
        synchronized (FMT) { ts = FMT.format(new Date()); }
        String line = ts + " " + level + "/" + (tag == null ? "" : tag) + ": " + (msg == null ? "" : msg);
        synchronized (LOCK) {
            LINES.addLast(line);
            while (LINES.size() > MAX_LINES) LINES.removeFirst();
            if (logFile == null) return;
            try {
                if (logFile.length() > MAX_FILE) {
                    String keep = readAllLocked();
                    int cut = Math.max(0, keep.length() - MAX_FILE / 2);
                    String tail = keep.substring(cut);
                    try (FileOutputStream out = new FileOutputStream(logFile, false)) {
                        out.write(tail.getBytes(StandardCharsets.UTF_8));
                    }
                }
                try (FileOutputStream out = new FileOutputStream(logFile, true)) {
                    out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
                }
            } catch (Throwable ignored) {}
        }
    }

    private static String readAllLocked() {
        StringBuilder sb = new StringBuilder();
        for (String line : LINES) sb.append(line).append('\n');
        return sb.toString();
    }

    public static String readAll() {
        synchronized (LOCK) {
            return LINES.isEmpty() ? "暂无日志" : readAllLocked();
        }
    }

    public static void clear() {
        synchronized (LOCK) {
            LINES.clear();
            if (logFile != null) {
                try (FileOutputStream out = new FileOutputStream(logFile, false)) { }
                catch (Throwable ignored) {}
            }
        }
    }

    public static String logPath() {
        synchronized (LOCK) { return logFile == null ? "" : logFile.getAbsolutePath(); }
    }
}
