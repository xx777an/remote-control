using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Threading;
using System.Windows.Forms;

// Renders the control panel with a pending incoming request, so the banner can be inspected.
static class BannerShot
{
    static void Until(Func<bool> ok, string message)
    {
        var watch = Stopwatch.StartNew();
        while (!ok() && watch.ElapsedMilliseconds < 8000) { Application.DoEvents(); Thread.Sleep(20); }
        if (!ok()) throw new Exception(message);
    }

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string python = args[0], fixture = args[1], dir = args[2], viewer = args[3], shot = args[4];
        Directory.CreateDirectory(dir);
        File.Copy(fixture, Path.Combine(dir, "fixture_backend.py"), true);
        string config = Path.Combine(dir, "config");
        File.WriteAllText(config, "numeric");
        string pin = new String('1', 64);
        File.WriteAllText(Path.Combine(dir, "local-pin"), pin);
        string viewerCopy = Path.Combine(dir, "fixture viewer.exe");
        if (!File.Exists(viewerCopy)) File.Copy(viewer, viewerCopy);

        var form = new TrialForm(new TrialProcess(python, Path.Combine(dir, "fixture_backend.py"), config, viewerCopy),
                                 "000000001", new TrialStore(Path.Combine(dir, "credentials"), "000000001"), true, numeric: true);
        form.Location = new Point(40, 40);
        form.Show();
        Until(() => form.Request.Enabled, "backend did not become ready");
        string emit = Path.Combine(dir, "emit");
        File.WriteAllText(emit + ".tmp", "REQUEST 1 ABCDEFGHIJKLMNOPQRSTUVWXY4 11\n");
        File.Move(emit + ".tmp", emit);
        Until(() => form.NoticeAllow.Enabled, "request banner did not appear");
        Application.DoEvents();
        Thread.Sleep(300);
        Application.DoEvents();
        using (var bitmap = new Bitmap(form.Width, form.Height))
        {
            form.DrawToBitmap(bitmap, new Rectangle(0, 0, form.Width, form.Height));
            bitmap.Save(shot, ImageFormat.Png);
        }
        Console.WriteLine("shot " + shot + " " + form.Width + "x" + form.Height + " notice=" + form.NoticeAllow.Enabled);
        form.Close();
        return 0;
    }
}
