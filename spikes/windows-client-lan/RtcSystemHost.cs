
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

class RtcSystemHost
{
    const string QueueDir = @"C:\ProgramData\HermesRtc\syshost";
    static string LogPath = Path.Combine(QueueDir, "host.log");
    static object logLock = new object();
    static void Log(string s) {
        lock (logLock) {
            try { File.AppendAllText(LogPath, DateTime.Now.ToString("HH:mm:ss.fff") + " " + s + "\r\n", Encoding.UTF8); } catch {}
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO {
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

    static void EnablePriv(string name) {
        IntPtr tok;
        if (!OpenProcessToken(GetCurrentProcess(), 0x28, out tok)) return;
        try {
            LUID luid;
            if (!LookupPrivilegeValue(null, name, out luid)) return;
            TOKEN_PRIVILEGES tp = new TOKEN_PRIVILEGES();
            tp.PrivilegeCount = 1; tp.Luid = luid; tp.Attributes = 2;
            AdjustTokenPrivileges(tok, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero);
        } finally { CloseHandle(tok); }
    }

    static void SecureQueueDir() {
        Directory.CreateDirectory(QueueDir);
        try {
            var di = new DirectoryInfo(QueueDir);
            var sec = di.GetAccessControl();
            sec.SetAccessRuleProtection(true, false);
            var admin = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
            var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
            sec.AddAccessRule(new FileSystemAccessRule(admin, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            sec.AddAccessRule(new FileSystemAccessRule(system, FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            di.SetAccessControl(sec);
        } catch (Exception ex) { Log("acl: " + ex.Message); }
    }

    static string Quote(string s) {
        if (s == null) return "\"\"";
        if (s.Length > 0 && s.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0) return s;
        var sb = new StringBuilder("\"");
        int bs = 0;
        foreach (char c in s) {
            if (c == '\\') { bs++; continue; }
            if (c == '"') { sb.Append('\\', bs * 2 + 1); sb.Append('"'); bs = 0; continue; }
            if (bs > 0) { sb.Append('\\', bs); bs = 0; }
            sb.Append(c);
        }
        if (bs > 0) sb.Append('\\', bs * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static bool Launch(string exe, string[] args, string cwd, string logPath, int ownerPid, out int pid, out string error) {
        pid = 0; error = "";
        EnablePriv("SeTcbPrivilege"); EnablePriv("SeAssignPrimaryTokenPrivilege"); EnablePriv("SeIncreaseQuotaPrivilege");
        IntPtr tok = IntPtr.Zero, dup = IntPtr.Zero, log = IntPtr.Zero, nul = IntPtr.Zero;
        try {
            if (!OpenProcessToken(GetCurrentProcess(), 0xF01FF, out tok)) { error = "OpenProcessToken " + Marshal.GetLastWin32Error(); return false; }
            if (!DuplicateTokenEx(tok, 0x02000000, IntPtr.Zero, 2, 1, out dup)) { error = "DuplicateTokenEx " + Marshal.GetLastWin32Error(); return false; }
            int session = (int)WTSGetActiveConsoleSessionId();
            if (session == -1 || session == 0) session = 1;
            if (!SetTokenInformation(dup, 12, ref session, 4)) { error = "SetTokenInformation " + Marshal.GetLastWin32Error(); return false; }
            var cmd = new StringBuilder(Quote(exe));
            foreach (string a in args) { cmd.Append(' '); cmd.Append(Quote(a)); }
            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            si.lpDesktop = @"winsta0\default";
            if (!String.IsNullOrEmpty(logPath)) {
                var sa = new SECURITY_ATTRIBUTES(); sa.nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES)); sa.bInheritHandle = true;
                log = CreateFileW(logPath, 0x4, 0x7, ref sa, 4, 0x80, IntPtr.Zero);
                nul = CreateFileW("NUL", 0x80000000, 0x3, ref sa, 3, 0, IntPtr.Zero);
                if (log != new IntPtr(-1) && nul != new IntPtr(-1)) {
                    SetHandleInformation(log, 1, 1);
                    si.dwFlags = 0x100; si.hStdInput = nul; si.hStdOutput = log; si.hStdError = log;
                }
            }
            PROCESS_INFORMATION pi;
            uint flags = 0x400 | 0x08000000; // CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
            bool ok = CreateProcessAsUserW(dup, exe, cmd, IntPtr.Zero, IntPtr.Zero, true, flags, IntPtr.Zero, cwd, ref si, out pi);
            if (!ok) { error = "CreateProcessAsUser " + Marshal.GetLastWin32Error(); return false; }
            pid = pi.dwProcessId;
            int myPid = (int)GetCurrentProcessId();
            string reqId = currentId;
            IntPtr child = pi.hProcess, thread = pi.hThread;
            // Wait for the child, or terminate it if the requesting supervisor dies.
            IntPtr owner = ownerPid > 0 ? OpenProcess(0x00100000, false, ownerPid) : IntPtr.Zero;
            Thread t = new Thread(delegate() {
                try {
                    if (owner != IntPtr.Zero) {
                        IntPtr[] hs = new IntPtr[] { child, owner };
                        uint w = WaitForMultipleObjects(2, hs, false, 0xFFFFFFFF);
                        if (w == 1) { TryKill(child); WaitForSingleObject(child, 3000); }
                    } else WaitForSingleObject(child, 0xFFFFFFFF);
                    uint code; GetExitCodeProcess(child, out code);
                    if (!String.IsNullOrEmpty(reqId)) {
                        try { File.WriteAllText(Path.Combine(QueueDir, "done-" + reqId + ".json"), "{\"exit\":" + code + "}", new UTF8Encoding(false)); } catch {}
                    }
                } finally {
                    CloseHandle(child); CloseHandle(thread);
                    if (owner != IntPtr.Zero) CloseHandle(owner);
                }
            });
            t.IsBackground = true; t.Start();
            return true;
        } catch (Exception ex) { error = ex.GetType().Name + ": " + ex.Message; return false; }
        finally {
            if (log != IntPtr.Zero && log != new IntPtr(-1)) CloseHandle(log);
            if (nul != IntPtr.Zero && nul != new IntPtr(-1)) CloseHandle(nul);
            if (dup != IntPtr.Zero) CloseHandle(dup);
            if (tok != IntPtr.Zero) CloseHandle(tok);
        }
    }
    [ThreadStatic] static string currentId;
    static void TryKill(IntPtr h) { try { TerminateProcess(h, 1); } catch {} }

    static void Handle(string path, JavaScriptSerializer js) {
        string id = Path.GetFileNameWithoutExtension(path).Substring(4);
        currentId = id;
        var res = new Dictionary<string, object>();
        try {
            var d = js.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
            string exe = Convert.ToString(d["exe"]);
            string cwd = d.ContainsKey("cwd") ? Convert.ToString(d["cwd"]) : Path.GetDirectoryName(exe);
            string log = d.ContainsKey("log") ? Convert.ToString(d["log"]) : "";
            int owner = d.ContainsKey("owner") ? Convert.ToInt32(d["owner"]) : 0;
            var al = d.ContainsKey("args") ? (IEnumerable)d["args"] : new object[0];
            var args = new List<string>();
            foreach (object o in al) args.Add(Convert.ToString(o));
            int pid; string err;
            bool ok = Launch(exe, args.ToArray(), cwd, log, owner, out pid, out err);
            res["ok"] = ok; res["pid"] = pid; res["error"] = err;
            Log("launch " + id + " ok=" + ok + " pid=" + pid + " " + err + " exe=" + exe);
        } catch (Exception ex) {
            res["ok"] = false; res["pid"] = 0; res["error"] = ex.GetType().Name + ": " + ex.Message;
            Log("handle " + id + " error " + res["error"]);
        }
        try {
            string tmp = Path.Combine(QueueDir, "res-" + id + ".tmp");
            File.WriteAllText(tmp, js.Serialize(res), Encoding.UTF8);
            File.Move(tmp, Path.Combine(QueueDir, "res-" + id + ".json"));
        } catch (Exception ex) { Log("write res " + ex.Message); }
        try { File.Delete(path); } catch {}
    }

    static void Main(string[] args) {
        SecureQueueDir();
        Log("started pid=" + GetCurrentProcessId());
        var js = new JavaScriptSerializer();
        while (true) {
            try {
                string[] reqs = Directory.GetFiles(QueueDir, "req-*.json");
                Array.Sort(reqs, StringComparer.Ordinal);
                foreach (string req in reqs) {
                    try { Handle(req, js); } catch (Exception ex) { Log("req error " + ex.Message); }
                }
                // remove old results after a while
                foreach (string f in Directory.GetFiles(QueueDir, "res-*.json")) {
                    if (File.GetLastWriteTimeUtc(f) < DateTime.UtcNow.AddMinutes(-30)) { try { File.Delete(f); } catch {} }
                }
                foreach (string f in Directory.GetFiles(QueueDir, "done-*.json")) {
                    if (File.GetLastWriteTimeUtc(f) < DateTime.UtcNow.AddMinutes(-30)) { try { File.Delete(f); } catch {} }
                }
            } catch (Exception ex) { Log("loop " + ex.Message); }
            Thread.Sleep(80);
        }
    }
}
