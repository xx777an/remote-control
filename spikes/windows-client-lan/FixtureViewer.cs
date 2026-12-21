using System;
using System.IO;
using System.Drawing;
using System.Windows.Forms;
using System.Threading;

static class FixtureViewer
{
    [STAThread]
    static int Main(string[] args)
    {
        if (String.Join(" ", args) != "--url http://127.0.0.1:41001/live --control 127.0.0.1:41001 --input 127.0.0.1:41002 --cursor-host 127.0.0.1:41003 --cursor-shape host --cursor-mode local --seconds 900") return 2;
        if (File.Exists("fail-viewer")) return 5;
        var pid = System.Diagnostics.Process.GetCurrentProcess().Id.ToString();
        var audio = Environment.GetEnvironmentVariable("RTC_AUDIO_CONTROLS");
        if (!String.IsNullOrEmpty(audio)) {
            File.WriteAllText("viewer-audio-path", audio);
            File.WriteAllText(audio, "1 50");
        }
        var drop = Environment.GetEnvironmentVariable("RTC_DROP_MAILBOX");
        if (!String.IsNullOrEmpty(drop)) {
            File.WriteAllText("viewer-drop-path", drop);
            if (Environment.GetEnvironmentVariable("RTC_REVERSE_DRAG_PINNED") == "1" ||
                Environment.GetEnvironmentVariable("RTC_REVERSE_DRAG_EXPERIMENTAL") == "1") return 4;
        }
        File.WriteAllText("started.tmp", pid);
        File.Move("started.tmp", "viewer.started");
        if (File.Exists("config") && File.ReadAllText("config") == "numeric") {
            using (var form = new Form { StartPosition = FormStartPosition.Manual, Location = new Point(-20000, -20000) })
            using (var timer = new System.Windows.Forms.Timer { Interval = 100 }) {
                timer.Tick += delegate { if (File.Exists("viewer.exit")) form.Close(); };
                timer.Start(); Application.Run(form);
                if (File.Exists("viewer.linger")) Thread.Sleep(3500);
                return 0;
            }
        }
        for (int i = 0; i != 150; i++) {
            if (File.Exists("viewer.exit")) return 0;
            Thread.Sleep(100);
        }
        return 3;
    }
}
