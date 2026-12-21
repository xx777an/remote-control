using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Threading;

internal sealed class TrialProcess : IDisposable
{
    readonly string python, script, config, viewerPath;
    string featureDirectory, audioControls, dropMailbox;
    readonly ConcurrentQueue<string> messages = new ConcurrentQueue<string>();
    int queued, overflow;
    Process backend, viewer;
    IntPtr readyWindow;
    internal TrialProcess(string python, string script, string config, string viewer)
    {
        this.python = Path.GetFullPath(python);
        this.script = Path.GetFullPath(script);
        this.config = Path.GetFullPath(config);
        viewerPath = Path.GetFullPath(viewer);
    }
    internal void Start()
    {
        if (!File.Exists(python) || !File.Exists(script) || !File.Exists(config) || !File.Exists(viewerPath))
            throw new IOException("Missing trial runtime");
        var info = new ProcessStartInfo(python, "-u " + Quote(script) + " " + Quote(config)) {
            WorkingDirectory = Path.GetDirectoryName(script), UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.ASCII, StandardErrorEncoding = Encoding.ASCII
        };
        info.EnvironmentVariables.Remove("RTC_LAN_AUDIO_CONTROLS");
        info.EnvironmentVariables.Remove("RTC_LAN_AUDIO_WINDOWS");
        info.EnvironmentVariables.Remove("RTC_LAN_DROP_MAILBOX");
        info.EnvironmentVariables["RTC_LAN_DEVICE_NAME"] = Environment.MachineName;
        info.EnvironmentVariables["RTC_CONTROLLER_ONLY"] = "1";
        var features = Path.Combine(Path.GetDirectoryName(script), "features");
        var hasAudio = File.Exists(Path.Combine(features, "rtc_audio.py"));
        var hasDrop = File.Exists(Path.Combine(features, "rtc_drop_session.py"));
        if (hasAudio || hasDrop) {
            var storage = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            featureDirectory = Directory.CreateDirectory(Path.Combine(storage, "HermesRemoteClient", "view-" + Guid.NewGuid().ToString("N"))).FullName;
        }
        if (hasAudio) {
            audioControls = Path.Combine(featureDirectory, "volume");
            info.EnvironmentVariables["RTC_LAN_AUDIO_CONTROLS"] = audioControls;
            info.EnvironmentVariables["RTC_LAN_AUDIO_WINDOWS"] = "1";
        }
        if (hasDrop) {
            dropMailbox = Directory.CreateDirectory(Path.Combine(featureDirectory, "drop")).FullName;
            info.EnvironmentVariables["RTC_LAN_DROP_MAILBOX"] = dropMailbox;
        }
        backend = new Process { StartInfo = info };
        backend.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) {
            if (e.Data == null) { Interlocked.Exchange(ref overflow, 1); return; }
            if (e.Data.Length > 256 || Interlocked.Increment(ref queued) > 64) { Interlocked.Exchange(ref overflow, 1); return; }
            messages.Enqueue(e.Data);
        };
        backend.ErrorDataReceived += delegate { }; // Drain but never log backend text or credentials.
        backend.Start();
        backend.BeginOutputReadLine();
        backend.BeginErrorReadLine();
    }
    internal string OfflineHistoryFingerprint(bool numeric = false)
    {
        // Only used after a successful automatic bootstrap without a LAN address.
        const string begin = "-----BEGIN CERTIFICATE-----";
        const string end = "-----END CERTIFICATE-----";
        using (var file = File.OpenRead(Path.Combine(Path.GetDirectoryName(config), "identity.pem"))) {
            if (file.Length > 8192) return null;
            using (var reader = new StreamReader(file, Encoding.ASCII)) {
                string pem = reader.ReadToEnd().Trim();
                if (pem.Length <= begin.Length + end.Length || !pem.StartsWith(begin, StringComparison.Ordinal)
                    || !pem.EndsWith(end, StringComparison.Ordinal)) return null;
                byte[] der = Convert.FromBase64String(pem.Substring(begin.Length, pem.Length - begin.Length - end.Length));
                if (numeric) {
                    // Bootstrap already checked the private key and certificate. Match the
                    // Go gate's pin for the Ed25519 public key, not the legacy leaf hash.
                    using (var cert = new X509Certificate2(der)) {
                        if (cert.GetKeyAlgorithm() != "1.3.101.112") return null;
                        byte[] key = cert.GetPublicKey();
                        if (key.Length != 32) return null;
                        // RFC 8410 SubjectPublicKeyInfo: Ed25519 OID, absent parameters, 256-bit key.
                        byte[] header = { 0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00 };
                        der = new byte[header.Length + key.Length];
                        header.CopyTo(der, 0);
                        key.CopyTo(der, header.Length);
                    }
                }
                using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(der)).Replace("-", "").ToLowerInvariant();
            }
        }
    }
    internal bool Broken { get { return backend == null || backend.HasExited || Volatile.Read(ref overflow) != 0; } }
    internal bool TryMessage(out string message)
    {
        if (!messages.TryDequeue(out message)) return false;
        Interlocked.Decrement(ref queued);
        return true;
    }
    internal void Send(string command)
    {
        backend.StandardInput.WriteLine(command);
        backend.StandardInput.Flush();
    }
    internal void StartViewer(int http, int input, int cursor, string udp = null, string udpToken = null)
    {
        if (viewer != null) throw new InvalidOperationException("Viewer already owned");
        var argv = String.Format(CultureInfo.InvariantCulture,
            "--url http://127.0.0.1:{0}/live --control 127.0.0.1:{0} --input 127.0.0.1:{1} --cursor-host 127.0.0.1:{2} --cursor-shape host --cursor-mode local --seconds 900", http, input, cursor);
        if (!String.IsNullOrEmpty(udp)) argv += " --udp " + Quote(udp);
        if (!String.IsNullOrEmpty(udpToken)) argv += " --udp-token " + Quote(udpToken);
        var metrics = Environment.GetEnvironmentVariable("RTC_VIEWER_METRICS");
        var root = Path.GetDirectoryName(script);
        var trace = File.Exists(Path.Combine(root, "verify-viewer.on"));
        if (trace) metrics = Path.Combine(root, "ui-viewer.json");
        if (!String.IsNullOrEmpty(metrics) && Path.IsPathRooted(metrics)) argv += " --json " + Quote(Path.GetFullPath(metrics));
        viewer = new Process { StartInfo = new ProcessStartInfo(viewerPath, argv) {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.GetDirectoryName(viewerPath),
            RedirectStandardOutput = true, RedirectStandardError = true
        } };
        viewer.StartInfo.EnvironmentVariables.Remove("RTC_AUDIO_CONTROLS");
        viewer.StartInfo.EnvironmentVariables.Remove("RTC_AUDIO_WINDOWS");
        if (audioControls != null) {
            viewer.StartInfo.EnvironmentVariables["RTC_AUDIO_CONTROLS"] = audioControls;
            viewer.StartInfo.EnvironmentVariables["RTC_AUDIO_WINDOWS"] = "1";
        }
        viewer.StartInfo.EnvironmentVariables.Remove("RTC_DROP_MAILBOX");
        viewer.StartInfo.EnvironmentVariables.Remove("RTC_REVERSE_DRAG_PINNED");
        viewer.StartInfo.EnvironmentVariables.Remove("RTC_REVERSE_DRAG_EXPERIMENTAL");
        if (dropMailbox != null) viewer.StartInfo.EnvironmentVariables["RTC_DROP_MAILBOX"] = dropMailbox;
        {
            // Keep the last viewer run's output on disk: controls, decode and HTTP reconnect
            // diagnostics are only useful after something froze.
            var log = Path.Combine(root, "ui-viewer.log");
            try { File.WriteAllText(log, ""); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            viewer.StartInfo.StandardOutputEncoding = Encoding.UTF8;
            viewer.StartInfo.StandardErrorEncoding = Encoding.UTF8;
            var gate = new object();
            int written = 0;
            DataReceivedEventHandler observe = delegate(object sender, DataReceivedEventArgs e) {
                if (e.Data == null) return;
                lock (gate) {
                    if (written >= 262144) return;
                    written += e.Data.Length + 2;
                    try { File.AppendAllText(log, e.Data + Environment.NewLine, Encoding.UTF8); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            };
            viewer.OutputDataReceived += observe;
            viewer.ErrorDataReceived += observe;
        }
        if (!viewer.Start()) throw new IOException("Viewer did not start");
        viewer.BeginOutputReadLine();
        viewer.BeginErrorReadLine();
    }
    [DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    delegate bool VisitWindow(IntPtr hwnd, IntPtr context);
    [DllImport("kernel32.dll")]
    static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")]
    static extern IntPtr GetThreadDesktop(uint thread);
    [DllImport("user32.dll")]
    static extern bool EnumDesktopWindows(IntPtr desktop, VisitWindow visit, IntPtr context);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetClassName(IntPtr hwnd, StringBuilder name, int capacity);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
    static extern int WindowStyle(IntPtr hwnd, int index);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam,
                                            uint flags, uint timeout, out IntPtr result);
    static IntPtr NativeViewerWindow(int processId)
    {
        var desktop = GetThreadDesktop(GetCurrentThreadId());
        if (desktop == IntPtr.Zero) return IntPtr.Zero;
        var found = IntPtr.Zero;
        var name = new StringBuilder(64);
        EnumDesktopWindows(desktop, delegate(IntPtr hwnd, IntPtr context) {
            uint pid;
            if (GetWindowThreadProcessId(hwnd, out pid) != 0 && pid == processId &&
                (WindowStyle(hwnd, -16) & 0x10000000) != 0 &&
                GetClassName(hwnd, name, name.Capacity) != 0 && name.ToString() == "vpldec-s42") {
                found = hwnd;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }
    internal bool ViewerExited { get { return viewer != null && viewer.HasExited; } }
    internal bool ViewingWindowClosed {
        get {
            uint pid;
            // Test identity, not visibility/responsiveness: minimize and temporary
            // renderer stalls do not close a session. Detached views are other PIDs.
            return ViewerExited || (viewer != null && readyWindow != IntPtr.Zero &&
                (GetWindowThreadProcessId(readyWindow, out pid) == 0 || pid != viewer.Id));
        }
    }
    internal bool ViewerReady {
        get {
            if (viewer == null || viewer.HasExited) return false;
            viewer.Refresh();
            // Use the viewer's own native top-level window on this desktop.
            // MainWindowHandle can filter it out on a private window station.
            var hwnd = NativeViewerWindow(viewer.Id);
            if (hwnd == IntPtr.Zero) hwnd = viewer.MainWindowHandle;
            uint pid;
            IntPtr ignored;
            // Process.Start alone misses loader and early graphics failures.
            // WM_NULL does not inject input or require a frame from the remote peer.
            bool ready = hwnd != IntPtr.Zero && GetWindowThreadProcessId(hwnd, out pid) != 0 && pid == viewer.Id &&
                SendMessageTimeout(hwnd, 0, IntPtr.Zero, IntPtr.Zero, 3, 25, out ignored) != IntPtr.Zero && !viewer.HasExited;
            if (ready) readyWindow = hwnd;
            return ready;
        }
    }
    internal void StopViewer()
    {
        var owned = viewer;
        viewer = null;
        readyWindow = IntPtr.Zero;
        Reap(owned, 0);
        if (audioControls != null) {
            DeleteFile(audioControls);
            DeleteFile(audioControls + ".tmp");
        }
    }
    static void DeleteFile(string path) {
        try { File.Delete(path); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
    public void Dispose()
    {
        StopViewer();
        var owned = backend;
        try { if (owned != null && !owned.HasExited) Send("QUIT"); }
        catch (IOException) { }
        catch (InvalidOperationException) { }
        // Let the host release input and retire its lease before killing the sidecar.
        finally {
            backend = null; Reap(owned, 5500);
            if (featureDirectory != null) {
                try { Directory.Delete(featureDirectory, true); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                featureDirectory = audioControls = dropMailbox = null;
            }
        }
    }
    static void Reap(Process owned, int wait)
    {
        if (owned == null) return;
        using (owned) {
            try {
                if (!owned.WaitForExit(wait)) { owned.Kill(); owned.WaitForExit(1000); }
            } catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
        }
    }
    internal static string Quote(string value)
    {
        // Absolute file paths cannot contain quotes or end in a directory separator.
        if (value.IndexOf('"') >= 0 || value.EndsWith("\\") || value.EndsWith("/")) throw new ArgumentException("Expected a file path");
        return "\"" + value + "\"";
    }
}
