// yuankong desktop SYSTEM service host.
// Runs as a Windows service (LocalSystem, automatic start). Accepts only local
// Administrators/SYSTEM ACL-protected queue requests and launches a child into
// the active console session with a SYSTEM token. This proves the service +
// secure-desktop launch path before the authenticated backend is attached.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

class RtcSystemService : ServiceBase
{
    readonly QueueWorker worker;
    readonly string managedConfig;
    public RtcSystemService(string queueDir, string managedConfig, string serviceName = "yuankong-service")
    {
        ServiceName = String.IsNullOrEmpty(serviceName) ? "yuankong-service" : serviceName;
        CanStop = true;
        CanPauseAndContinue = false;
        AutoLog = true;
        this.managedConfig = managedConfig;
        worker = new QueueWorker(queueDir, managedConfig);
    }
    protected override void OnStart(string[] args)
    {
        worker.Start();
    }
    protected override void OnStop()
    {
        worker.Stop();
    }
    public static void Main(string[] args)
    {
        string queue = @"C:\ProgramData\yuankong\syshost";
        string managed = "";
        string serviceName = "yuankong-service";
        bool console = false;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--queue" && i + 1 < args.Length) queue = args[++i];
            else if (args[i] == "--managed" && i + 1 < args.Length) managed = args[++i];
            else if (args[i] == "--service-name" && i + 1 < args.Length) serviceName = args[++i];
            else if (args[i] == "--console") console = true;
        }
        if (console)
        {
            var w = new QueueWorker(queue, managed);
            w.Start();
            Console.WriteLine("RtcSystemService console queue=" + queue + " managed=" + managed);
            Thread.Sleep(Timeout.Infinite);
            return;
        }
        ServiceBase.Run(new RtcSystemService(queue, managed, serviceName));
    }
}

class QueueWorker
{
    const string QueueDefault = @"C:\ProgramData\yuankong\syshost";
    readonly string queueDir;
    readonly string managedConfig;
    readonly object logLock = new object();
    readonly object managedLock = new object();
    readonly List<Thread> managedThreads = new List<Thread>();
    volatile bool stopping;
    Thread thread;
    string managedStopFlag = "";
    [ThreadStatic] static string currentId;

    public QueueWorker(string queueDir, string managedConfig = null)
    {
        this.queueDir = String.IsNullOrEmpty(queueDir) ? QueueDefault : queueDir;
        this.managedConfig = managedConfig;
        LogPath = Path.Combine(this.queueDir, "host.log");
    }
    string LogPath;

    public void Start()
    {
        SecureQueueDir();
        Log("service started pid=" + GetCurrentProcessId() + " queue=" + queueDir);
        StartManaged();
        thread = new Thread(Loop);
        thread.IsBackground = true;
        thread.Start();
    }
    public void Stop()
    {
        Log("service stopping");
        // Let managed supervisors notice the stop flag and shut down their own
        // children (backend/engine) cleanly before killing anything left over.
        if (!String.IsNullOrEmpty(managedStopFlag)) {
            try { File.WriteAllText(managedStopFlag, "stop"); } catch { }
        }
        Thread.Sleep(2000);
        stopping = true;
        if (thread != null) thread.Join(3000);
        Thread[] threads;
        lock (managedLock) threads = managedThreads.ToArray();
        foreach (Thread t in threads) { try { t.Join(3000); } catch { } }
        Log("service stopped");
    }

    class ManagedEntry
    {
        public string Name, Exe, Cwd, Log, Desktop;
        public string[] Args;
        public int RestartMs;
    }

    void StartManaged()
    {
        if (String.IsNullOrEmpty(managedConfig) || !File.Exists(managedConfig)) return;
        try
        {
            var js = new JavaScriptSerializer();
            var d = js.Deserialize<Dictionary<string, object>>(File.ReadAllText(managedConfig, Encoding.UTF8));
            if (d == null) { Log("managed config empty"); return; }
            if (d.ContainsKey("stop_flag"))
            {
                managedStopFlag = Convert.ToString(d["stop_flag"]);
                try { if (File.Exists(managedStopFlag)) File.Delete(managedStopFlag); } catch { }
            }
            var list = d.ContainsKey("processes") ? (IEnumerable)d["processes"] : new object[0];
            foreach (object o in list)
            {
                var pd = o as Dictionary<string, object>;
                if (pd == null) continue;
                var e = new ManagedEntry();
                e.Name = pd.ContainsKey("name") ? Convert.ToString(pd["name"]) : "managed";
                e.Exe = pd.ContainsKey("exe") ? Convert.ToString(pd["exe"]) : "";
                e.Cwd = pd.ContainsKey("cwd") ? Convert.ToString(pd["cwd"]) : Path.GetDirectoryName(e.Exe);
                e.Log = pd.ContainsKey("log") ? Convert.ToString(pd["log"]) : "";
                e.Desktop = ValidDesktop(pd.ContainsKey("desktop") ? Convert.ToString(pd["desktop"]) : "");
                if (e.Desktop == null) e.Desktop = @"winsta0\default";
                e.RestartMs = pd.ContainsKey("restart_ms") ? Convert.ToInt32(pd["restart_ms"]) : 3000;
                var al = pd.ContainsKey("args") ? (IEnumerable)pd["args"] : new object[0];
                var args = new List<string>();
                foreach (object a in al) args.Add(Convert.ToString(a));
                e.Args = args.ToArray();
                if (String.IsNullOrEmpty(e.Exe)) { Log("managed entry missing exe"); continue; }
                var t = new Thread(delegate() { ManagedLoop(e); });
                t.IsBackground = true;
                lock (managedLock) managedThreads.Add(t);
                t.Start();
            }
            Log("managed configured count=" + managedThreads.Count);
        }
        catch (Exception ex) { Log("managed config error: " + ex.Message); }
    }

    void ManagedLoop(ManagedEntry e)
    {
        Log("managed start " + e.Name + " exe=" + e.Exe);
        int delaySteps = Math.Max(1, e.RestartMs / 100);
        while (!stopping)
        {
            var exited = new ManualResetEventSlim(false);
            uint code = 0;
            int pid; string err;
            bool ok = Launch(e.Exe, e.Args, e.Cwd, e.Log, 0, e.Desktop, out pid, out err,
                delegate(uint c) { code = c; try { exited.Set(); } catch { } });
            if (!ok)
            {
                Log("managed launch failed " + e.Name + " " + err);
                for (int i = 0; i < delaySteps && !stopping; i++) Thread.Sleep(100);
                continue;
            }
            Log("managed launched " + e.Name + " pid=" + pid);
            while (!stopping && !exited.Wait(200)) { }
            if (stopping)
            {
                try { var pr = Process.GetProcessById(pid); pr.Kill(); } catch { }
                break;
            }
            Log("managed exited " + e.Name + " code=" + code);
            for (int i = 0; i < delaySteps && !stopping; i++) Thread.Sleep(100);
        }
        Log("managed stopped " + e.Name);
    }
    void Log(string s)
    {
        lock (logLock)
        {
            try { File.AppendAllText(LogPath, DateTime.Now.ToString("HH:mm:ss.fff") + " " + s + "\r\n", Encoding.UTF8); } catch { }
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO
    {
        public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }
    [StructLayout(LayoutKind.Sequential)]
    struct SECURITY_ATTRIBUTES { public int nLength; public IntPtr lpSecurityDescriptor; public bool bInheritHandle; }
    [StructLayout(LayoutKind.Sequential)]
    struct LUID { public uint LowPart; public int HighPart; }
    [StructLayout(LayoutKind.Sequential)]
    struct TOKEN_PRIVILEGES { public uint PrivilegeCount; public LUID Luid; public uint Attributes; }

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcessAsUserW(IntPtr hToken, string lpApplicationName, StringBuilder lpCommandLine,
        IntPtr lpProcessAttributes, IntPtr lpThreadAttributes, bool bInheritHandles, uint dwCreationFlags,
        IntPtr lpEnvironment, string lpCurrentDirectory, ref STARTUPINFO lpStartupInfo, out PROCESS_INFORMATION lpProcessInformation);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool OpenProcessToken(IntPtr hProcess, uint access, out IntPtr hToken);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool DuplicateTokenEx(IntPtr hExistingToken, uint access, IntPtr tokenAttributes,
        int impersonationLevel, int tokenType, out IntPtr hNewToken);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool SetTokenInformation(IntPtr hToken, int infoClass, ref int info, int len);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool LookupPrivilegeValue(string host, string name, out LUID luid);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool AdjustTokenPrivileges(IntPtr hToken, bool disableAll, ref TOKEN_PRIVILEGES newState, int len, IntPtr prev, IntPtr retLen);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForMultipleObjects(uint count, IntPtr[] handles, bool waitAll, uint ms);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForSingleObject(IntPtr h, uint ms);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetExitCodeProcess(IntPtr h, out uint code);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr h, uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern IntPtr CreateFileW(string name, uint access, uint share, ref SECURITY_ATTRIBUTES sa,
        uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll")] static extern bool SetHandleInformation(IntPtr h, uint mask, uint flags);
    [DllImport("kernel32.dll")] static extern uint WTSGetActiveConsoleSessionId();

    static void EnablePriv(string name)
    {
        IntPtr tok;
        if (!OpenProcessToken(GetCurrentProcess(), 0x28, out tok)) return;
        try
        {
            LUID luid;
            if (!LookupPrivilegeValue(null, name, out luid)) return;
            TOKEN_PRIVILEGES tp = new TOKEN_PRIVILEGES();
            tp.PrivilegeCount = 1; tp.Luid = luid; tp.Attributes = 2;
            AdjustTokenPrivileges(tok, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero);
        }
        finally { CloseHandle(tok); }
    }

    void SecureQueueDir()
    {
        Directory.CreateDirectory(queueDir);
        try
        {
            var di = new DirectoryInfo(queueDir);
            var sec = di.GetAccessControl();
            sec.SetAccessRuleProtection(true, false);
            var admin = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
            var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
            sec.AddAccessRule(new FileSystemAccessRule(admin, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            sec.AddAccessRule(new FileSystemAccessRule(system, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            di.SetAccessControl(sec);
        }
        catch (Exception ex) { Log("acl: " + ex.Message); }
    }

    static string Quote(string s)
    {
        if (s == null) return "\"\"";
        if (s.Length > 0 && s.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return s;
        var sb = new StringBuilder("\"");
        int bs = 0;
        foreach (char c in s)
        {
            if (c == '\\') { bs++; continue; }
            if (c == '"') { sb.Append('\\', bs * 2 + 1); sb.Append('"'); bs = 0; continue; }
            if (bs > 0) { sb.Append('\\', bs); bs = 0; }
            sb.Append(c);
        }
        if (bs > 0) sb.Append('\\', bs * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static string ValidDesktop(string d)
    {
        if (String.IsNullOrEmpty(d)) return @"winsta0\default";
        // Only explicit window-station\desktop names; "input" is resolved by worker/orchestrator.
        string low = d.ToLowerInvariant();
        if (low == "default" || low == "winlogon" || low == "screen-saver")
            return @"winsta0\" + d;
        if (low == @"winsta0\default" || low == @"winsta0\winlogon" || low == @"winsta0\screen-saver")
            return d;
        return null;
    }

    bool Launch(string exe, string[] args, string cwd, string logPath, int ownerPid, string desktop, out int pid, out string error, Action<uint> onExit = null)
    {
        pid = 0; error = "";
        EnablePriv("SeTcbPrivilege"); EnablePriv("SeAssignPrimaryTokenPrivilege"); EnablePriv("SeIncreaseQuotaPrivilege");
        IntPtr tok = IntPtr.Zero, dup = IntPtr.Zero, log = IntPtr.Zero, nul = IntPtr.Zero;
        try
        {
            if (!OpenProcessToken(GetCurrentProcess(), 0xF01FF, out tok)) { error = "OpenProcessToken " + Marshal.GetLastWin32Error(); return false; }
            if (!DuplicateTokenEx(tok, 0x02000000, IntPtr.Zero, 2, 1, out dup)) { error = "DuplicateTokenEx " + Marshal.GetLastWin32Error(); return false; }
            int session = (int)WTSGetActiveConsoleSessionId();
            if (session == -1 || session == 0) session = 1;
            if (!SetTokenInformation(dup, 12, ref session, 4)) { error = "SetTokenInformation " + Marshal.GetLastWin32Error(); return false; }
            var cmd = new StringBuilder(Quote(exe));
            foreach (string a in args) { cmd.Append(' '); cmd.Append(Quote(a)); }
            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            si.lpDesktop = desktop;
            if (!String.IsNullOrEmpty(logPath))
            {
                var sa = new SECURITY_ATTRIBUTES(); sa.nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES)); sa.bInheritHandle = true;
                log = CreateFileW(logPath, 0x4, 0x7, ref sa, 4, 0x80, IntPtr.Zero);
                nul = CreateFileW("NUL", 0x80000000, 0x3, ref sa, 3, 0, IntPtr.Zero);
                if (log != new IntPtr(-1) && nul != new IntPtr(-1))
                {
                    SetHandleInformation(log, 1, 1);
                    si.dwFlags = 0x100; si.hStdInput = nul; si.hStdOutput = log; si.hStdError = log;
                }
            }
            PROCESS_INFORMATION pi;
            uint flags = 0x400 | 0x08000000; // CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
            bool ok = CreateProcessAsUserW(dup, exe, cmd, IntPtr.Zero, IntPtr.Zero, true, flags, IntPtr.Zero, cwd, ref si, out pi);
            if (!ok) { error = "CreateProcessAsUser " + Marshal.GetLastWin32Error(); return false; }
            pid = pi.dwProcessId;
            string reqId = currentId;
            IntPtr child = pi.hProcess, thread = pi.hThread;
            IntPtr owner = ownerPid > 0 ? OpenProcess(0x00100000, false, ownerPid) : IntPtr.Zero;
            Thread t = new Thread(delegate()
            {
                try
                {
                    if (owner != IntPtr.Zero)
                    {
                        IntPtr[] hs = new IntPtr[] { child, owner };
                        uint w = WaitForMultipleObjects(2, hs, false, 0xFFFFFFFF);
                        if (w == 1) { TryKill(child); WaitForSingleObject(child, 3000); }
                    }
                    else WaitForSingleObject(child, 0xFFFFFFFF);
                    uint code; GetExitCodeProcess(child, out code);
                    if (onExit != null) { try { onExit(code); } catch { } }
                    if (!String.IsNullOrEmpty(reqId))
                    {
                        try { File.WriteAllText(Path.Combine(queueDir, "done-" + reqId + ".json"), "{\"exit\":" + code + "}", new UTF8Encoding(false)); } catch { }
                    }
                }
                finally
                {
                    CloseHandle(child); CloseHandle(thread);
                    if (owner != IntPtr.Zero) CloseHandle(owner);
                }
            });
            t.IsBackground = true; t.Start();
            return true;
        }
        catch (Exception ex) { error = ex.GetType().Name + ": " + ex.Message; return false; }
        finally
        {
            if (log != IntPtr.Zero && log != new IntPtr(-1)) CloseHandle(log);
            if (nul != IntPtr.Zero && nul != new IntPtr(-1)) CloseHandle(nul);
            if (dup != IntPtr.Zero) CloseHandle(dup);
            if (tok != IntPtr.Zero) CloseHandle(tok);
        }
    }
    static void TryKill(IntPtr h) { try { TerminateProcess(h, 1); } catch { } }

    void Handle(string path, JavaScriptSerializer js)
    {
        string id = Path.GetFileNameWithoutExtension(path).Substring(4);
        currentId = id;
        var res = new Dictionary<string, object>();
        try
        {
            var d = js.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
            string exe = Convert.ToString(d["exe"]);
            string cwd = d.ContainsKey("cwd") ? Convert.ToString(d["cwd"]) : Path.GetDirectoryName(exe);
            string log = d.ContainsKey("log") ? Convert.ToString(d["log"]) : "";
            int owner = d.ContainsKey("owner") ? Convert.ToInt32(d["owner"]) : 0;
            string desktop = ValidDesktop(d.ContainsKey("desktop") ? Convert.ToString(d["desktop"]) : "");
            var al = d.ContainsKey("args") ? (IEnumerable)d["args"] : new object[0];
            var args = new List<string>();
            foreach (object o in al) args.Add(Convert.ToString(o));
            int pid; string err;
            bool ok;
            if (desktop == null) { ok = false; pid = 0; err = "invalid desktop"; }
            else ok = Launch(exe, args.ToArray(), cwd, log, owner, desktop, out pid, out err);
            res["ok"] = ok; res["pid"] = pid; res["error"] = err; res["desktop"] = desktop;
            Log("launch " + id + " ok=" + ok + " pid=" + pid + " desktop=" + desktop + " " + err + " exe=" + exe);
        }
        catch (Exception ex)
        {
            res["ok"] = false; res["pid"] = 0; res["error"] = ex.GetType().Name + ": " + ex.Message;
            Log("handle " + id + " error " + res["error"]);
        }
        try
        {
            string tmp = Path.Combine(queueDir, "res-" + id + ".tmp");
            File.WriteAllText(tmp, js.Serialize(res), Encoding.UTF8);
            File.Move(tmp, Path.Combine(queueDir, "res-" + id + ".json"));
        }
        catch (Exception ex) { Log("write res " + ex.Message); }
        try { File.Delete(path); } catch { }
    }

    void Loop()
    {
        var js = new JavaScriptSerializer();
        while (!stopping)
        {
            try
            {
                string[] reqs = Directory.GetFiles(queueDir, "req-*.json");
                Array.Sort(reqs, StringComparer.Ordinal);
                foreach (string req in reqs)
                {
                    if (stopping) break;
                    try { Handle(req, js); } catch (Exception ex) { Log("req error " + ex.Message); }
                }
                foreach (string f in Directory.GetFiles(queueDir, "res-*.json"))
                    if (File.GetLastWriteTimeUtc(f) < DateTime.UtcNow.AddMinutes(-30)) { try { File.Delete(f); } catch { } }
                foreach (string f in Directory.GetFiles(queueDir, "done-*.json"))
                    if (File.GetLastWriteTimeUtc(f) < DateTime.UtcNow.AddMinutes(-30)) { try { File.Delete(f); } catch { } }
            }
            catch (Exception ex) { Log("loop " + ex.Message); }
            Thread.Sleep(80);
        }
    }
}
