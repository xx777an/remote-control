using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.ServiceProcess;

sealed class SessionProbe : ServiceBase
{
    [DllImport("kernel32.dll")]
    static extern uint WTSGetActiveConsoleSessionId();

    SessionProbe()
    {
        ServiceName = "RemoteControlSessionProbe";
        AutoLog = false;
        CanStop = true;
        CanHandleSessionChangeEvent = true;
    }

    protected override void OnStart(string[] args) { Record("started"); }
    protected override void OnStop() { Record("stopped"); }
    protected override void OnSessionChange(SessionChangeDescription change)
    {
        if (change.Reason == SessionChangeReason.SessionLock || change.Reason == SessionChangeReason.SessionUnlock)
            Record(change.Reason + " target-session=" + change.SessionId);
    }

    static void Record(string state)
    {
        using (var process = Process.GetCurrentProcess())
        {
            var path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "sessions.txt");
            File.AppendAllText(path, String.Format("{0} service-session={1} console-session={2}\r\n",
                state, process.SessionId, WTSGetActiveConsoleSessionId()));
        }
    }

    static void Main() { Run(new SessionProbe()); }
}
